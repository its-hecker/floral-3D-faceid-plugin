#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# The reference Java method is Copyright (C) 2023 The Android Open Source Project.
"""Apply guarded HIDL Face startup, callback, challenge and enrollment fixes."""

import argparse
import hashlib
import os
from pathlib import Path
import stat
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import face_callback
import face_init


TARGET = Path("frameworks/base/services/core/java/com/android/server/biometrics/"
              "sensors/face/hidl/HidlToAidlSessionAdapter.java")
ORIGINAL_METHOD = """    @Override
    public void revokeChallenge(long challenge) throws RemoteException {
        final boolean shouldRevoke = decrementChallengeCount() == 0;
        if (!shouldRevoke) {
            Slog.w(TAG, "scheduleRevokeChallenge skipped - challenge still in use: "
                    + mGeneratedChallengeCount);
            mHidlToAidlCallbackConverter.onError(0 /* deviceId */, mUserId,
                    BiometricFaceConstants.FACE_ERROR_UNABLE_TO_PROCESS, 0 /* vendorCode */);
            return;
        }
        mGenerateChallengeCreatedAt = INVALID_VALUE;
        mGenerateChallengeResult = INVALID_VALUE;
        mSession.get().revokeChallenge();
        mHidlToAidlCallbackConverter.onChallengeRevoked(0L);
    }
"""
ORIGINAL_CALLBACK = """            mHidlToAidlCallbackConverter.onError(0 /* deviceId */, mUserId,
                    BiometricFaceConstants.FACE_ERROR_UNABLE_TO_PROCESS, 0 /* vendorCode */);"""
FIXED_CALLBACK = """            // Release this client's reference without invalidating another client's challenge.
            // FaceRevokeChallengeClient needs its completion callback to advance the queue.
            mHidlToAidlCallbackConverter.onChallengeRevoked(challenge);"""
FIXED_METHOD = ORIGINAL_METHOD.replace(ORIGINAL_CALLBACK, FIXED_CALLBACK)

AIDL_CLIENT = Path("frameworks/base/services/core/java/com/android/server/biometrics/"
                   "sensors/face/aidl/FaceEnrollClient.java")
ORIGINAL_ENROLL_METHOD = """    @Override
    public ICancellationSignal enroll(HardwareAuthToken hat, byte type, byte[] features,
            NativeHandle previewSurface) throws RemoteException {
        final ArrayList<Byte> token = new ArrayList<>();
        final byte[] hardwareAuthTokenArray = HardwareAuthTokenUtils.toByteArray(hat);
        for (byte b : hardwareAuthTokenArray) {
            token.add(b);
        }
        final ArrayList<Integer> disabledFeatures = new ArrayList<>();
        for (byte b: features) {
            disabledFeatures.add(AidlConversionUtils.convertAidlToFrameworkFeature(b));
        }
        mSession.get().enroll(token, ENROLL_TIMEOUT_SEC, disabledFeatures);
        return new Cancellation();
    }
"""
ORIGINAL_ENROLL_FEATURES = """        final ArrayList<Integer> disabledFeatures = new ArrayList<>();
        for (byte b: features) {
            disabledFeatures.add(AidlConversionUtils.convertAidlToFrameworkFeature(b));
        }
"""
FIXED_ENROLL_FEATURES = """        final ArrayList<Integer> disabledFeatures = new ArrayList<>();
        boolean requireDiversePoses = false;
        for (byte b: features) {
            final int feature = AidlConversionUtils.convertAidlToFrameworkFeature(b);
            if (feature == BiometricFaceConstants.FEATURE_REQUIRE_REQUIRE_DIVERSITY) {
                requireDiversePoses = true;
            }
        }
        // AIDL requests enabled features; HIDL expects features to disable.
        if (!requireDiversePoses) {
            disabledFeatures.add(BiometricFaceConstants.FEATURE_REQUIRE_REQUIRE_DIVERSITY);
        }
        // Preserve HIDL's attention default: the AIDL client does not request it here.
"""
FIXED_ENROLL_METHOD = ORIGINAL_ENROLL_METHOD.replace(
    ORIGINAL_ENROLL_FEATURES, FIXED_ENROLL_FEATURES)
AIDL_FEATURE_BUILDER = """            List<Byte> featureList = new ArrayList<Byte>();
            if (mDebugConsent) {
                featureList.add(Feature.DEBUG);
            }

            boolean shouldAddDiversePoses = true;
            for (int disabledFeature : mDisabledFeatures) {
                if (AidlConversionUtils.convertFrameworkToAidlFeature(disabledFeature)
                        == Feature.REQUIRE_DIVERSE_POSES) {
                    shouldAddDiversePoses = false;
                }
            }

            if (shouldAddDiversePoses) {
                featureList.add(Feature.REQUIRE_DIVERSE_POSES);
            }

            final byte[] features = new byte[featureList.size()];
            for (int i = 0; i < featureList.size(); i++) {
                features[i] = featureList.get(i);
            }
"""


class UnsupportedSource(ValueError):
    pass


def replace_method(content, original, fixed, name):
    """Accept one exact known method; preserve every other byte and newline style."""
    newline = b"\r\n" if b"\r\n" in content else b"\n"
    before = original.replace("\n", newline.decode()).encode()
    after = fixed.replace("\n", newline.decode()).encode()
    before_count, after_count = content.count(before), content.count(after)
    if before_count == 0 and after_count == 1:
        return content, False
    if before_count != 1 or after_count != 0:
        raise UnsupportedSource(
            f"Unrecognized {name} method; no files changed. "
            "Provide HidlToAidlSessionAdapter.java for review instead of forcing the patch.")
    return content.replace(before, after, 1), True


def transform(content):
    updated, challenge_changed = replace_method(
        content, ORIGINAL_METHOD, FIXED_METHOD, "revokeChallenge")
    updated, enroll_changed = replace_method(
        updated, ORIGINAL_ENROLL_METHOD, FIXED_ENROLL_METHOD, "enroll")
    return updated, "patch available" if challenge_changed or enroll_changed else "already applied"


def validate_client(content):
    normalized = content.replace(b"\r\n", b"\n")
    if normalized.count(AIDL_FEATURE_BUILDER.encode()) != 1:
        raise UnsupportedSource(
            "Unrecognized AIDL enrollment feature builder; no files changed. "
            "Provide FaceEnrollClient.java for review instead of forcing the patch.")


def apply(rom_root, write=False):
    target = rom_root / TARGET
    if target.is_symlink() or not target.resolve().is_relative_to(rom_root.resolve()):
        raise UnsupportedSource("Refusing a symlinked or external HIDL session adapter")
    original = target.read_bytes()
    updated, status = transform(original)
    validate_client((rom_root / AIDL_CLIENT).read_bytes())
    plans = [(target, original, updated)]
    # Validate every reviewed method before writing any framework source.
    for patch in (face_init, face_callback):
        path = rom_root / patch.SOURCE
        if path.is_symlink() or not path.resolve().is_relative_to(rom_root.resolve()):
            raise UnsupportedSource("Refusing a symlinked or external Face source: " + str(path))
        content = path.read_bytes()
        plans.append((path, content, patch.transform(content)))
    face_init.validate_contract(rom_root)
    plans = [(path, before, after) for path, before, after in plans if before != after]
    status = "patch available" if plans else "already applied"
    if not plans or not write:
        return status, None

    backup_dir = rom_root / "out/face-framework-patches"
    backups = []
    staged = []
    try:
        for path, before, after in plans:
            digest = hashlib.sha256(before).hexdigest()
            backup = backup_dir / f"{path.stem}.{digest}.java.original"
            if backup.exists() and backup.read_bytes() != before:
                raise UnsupportedSource("Existing backup has different content; no source changed.")
            backups.append(backup)
        backup_dir.mkdir(parents=True, exist_ok=True)
        for (path, before, after), backup in zip(plans, backups):
            try:
                with backup.open("xb") as handle:
                    handle.write(before)
            except FileExistsError:
                if backup.read_bytes() != before:
                    raise UnsupportedSource("Existing backup has different content; no source changed.")
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".face-fix-", delete=False) as handle:
                temporary = Path(handle.name)
                staged.append((path, before, temporary))
                handle.write(after)
                handle.flush()
                os.fsync(handle.fileno())
            temporary.chmod(stat.S_IMODE(path.stat().st_mode))
        for path, before, temporary in staged:
            if path.read_bytes() != before:
                raise UnsupportedSource("Source changed during patch preparation; no source replaced.")
        for path, before, temporary in staged:
            os.replace(temporary, path)
    finally:
        for path, before, temporary in staged:
            temporary.unlink(missing_ok=True)
    return "applied", backups[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rom-root", type=Path, default=Path.cwd(),
                        help="ROM checkout root (default: current directory)")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="Validate without writing")
    action.add_argument("--apply", action="store_true", help="Back up and patch the known methods")
    args = parser.parse_args()
    try:
        status, backup = apply(args.rom_root.resolve(), write=args.apply)
    except (OSError, ValueError) as error:
        print(f"Face framework fixes: {error}", file=sys.stderr)
        return 1
    print(f"Face framework fixes: {status}")
    if backup:
        print(f"Backup: {backup}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
