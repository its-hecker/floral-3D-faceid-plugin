#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Initialize the HIDL Face session callback before activating a user."""

import argparse
import hashlib
import os
from pathlib import Path
import stat
import tempfile


SOURCE = Path("frameworks/base/services/core/java/com/android/server/biometrics/sensors/face/hidl/HidlToAidlSensorAdapter.java")
ORIGINAL_METHOD = """    private FaceUpdateActiveUserClient getFaceUpdateActiveUserClient(int userId) {
        return new FaceUpdateActiveUserClient(getContext(), this::getIBiometricsFace,
                mUserStartedCallback, userId, TAG, getSensorProperties().sensorId,
                BiometricLogger.ofUnknown(getContext(), getHandler()), getBiometricContext(),
                !getFaceUtilsInstance().getBiometricsForUser(getContext(), userId).isEmpty(),
                getAuthenticatorIds());
    }
"""
BEFORE = "return new FaceUpdateActiveUserClient(getContext(), this::getIBiometricsFace,"
AFTER = """return new FaceUpdateActiveUserClient(getContext(), () -> {
                    // Register the HIDL callback before the HAL activates a user.
                    getSession();
                    return getIBiometricsFace();
                },"""
FIXED_METHOD = ORIGINAL_METHOD.replace(BEFORE, AFTER, 1)


def transform(content):
    newline = "\r\n" if b"\r\n" in content else "\n"
    original = ORIGINAL_METHOD.replace("\n", newline).encode()
    fixed = FIXED_METHOD.replace("\n", newline).encode()
    if content.count(fixed) == 1 and content.count(original) == 0:
        return content
    if content.count(original) != 1 or content.count(fixed) != 0:
        raise ValueError("Review changed HIDL Face activation method before applying this fix")
    return content.replace(original, fixed, 1)


def configure(rom, write=False):
    path = rom / SOURCE
    if path.is_symlink():
        raise ValueError("Refusing to replace a symlinked HIDL Face sensor")
    original = path.read_bytes()
    replacement = transform(original)
    if replacement == original:
        return "already configured"
    if not write:
        return "patch available"
    backup = rom / "out/floral-face-callback" / (
        hashlib.sha256(original).hexdigest() + ".HidlToAidlSensorAdapter.java.original")
    backup.parent.mkdir(parents=True, exist_ok=True)
    try:
        with backup.open("xb") as handle:
            handle.write(original)
    except FileExistsError:
        if backup.read_bytes() != original:
            raise ValueError("Original-source backup differs: " + str(backup))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".face-callback-", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(replacement)
        temporary.chmod(stat.S_IMODE(path.stat().st_mode))
        if path.read_bytes() != original:
            raise ValueError("HIDL Face source changed during patch preparation")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return "configured; original saved at " + str(backup)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rom-root", type=Path, default=Path.cwd())
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        print(configure(args.rom_root.resolve(), args.apply))
    except (OSError, ValueError) as error:
        parser.exit(1, "Face callback fix: " + str(error) + "\n")


if __name__ == "__main__":
    main()
