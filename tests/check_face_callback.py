# SPDX-License-Identifier: Apache-2.0
"""Exercise pinned PixelOS methods against a HAL that requires a registered callback."""
from pathlib import Path
import argparse
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import face_callback



def method(source, signature):
    start = source.index(signature)
    brace = source.index("{", start)
    depth = 1
    end = brace + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


HARNESS = r'''
import java.util.*;
import java.util.function.*;
import java.time.Clock;

public class FaceCallbackRegression {
    static class UserHandle { static final int USER_NULL = -10000; }
    static class Context { }
    static class RemoteException extends Exception { }
    static class Slog {
        static void d(String t, String m) { }
        static void w(String t, String m) { }
        static void w(String t, String m, Exception e) { }
        static void e(String t, String m) { }
        static void e(String t, String m, Exception e) { }
    }
    static class Result { long value = 1; }
    static class Binder { boolean linkToDeath(Object who, int flags) { return true; } }
    static class AidlResponseHandler {
        final int user;
        AidlResponseHandler(int id) { user = id; }
    }
    static class HidlToAidlCallbackConverter {
        final AidlResponseHandler handler;
        HidlToAidlCallbackConverter(AidlResponseHandler h) { handler = h; }
    }
    static IBiometricsFace nextHal;
    static class IBiometricsFace {
        HidlToAidlCallbackConverter callback;
        int callbackCount;
        int activeUser = UserHandle.USER_NULL;
        static IBiometricsFace getService() throws RemoteException {
            if (nextHal == null) throw new NoSuchElementException();
            return nextHal;
        }
        Binder asBinder() { return new Binder(); }
        Result setCallback(HidlToAidlCallbackConverter c) throws RemoteException {
            callback = c;
            callbackCount++;
            return new Result();
        }
        void setActiveUser(int id) {
            if (callback == null) throw new NullPointerException("Native HAL callback is null");
            activeUser = id;
        }
        long generateChallenge() {
            if (callback == null || activeUser != callback.handler.user) {
                throw new AssertionError("Challenge has no callback for the active user");
            }
            return 123456789L;
        }
    }
    static class TestHal extends IBiometricsFace {
        TestHal(Context context, int id) { }
        @Override Result setCallback(HidlToAidlCallbackConverter c) {
            callback = c;
            return new Result();
        }
    }
    interface ISession { }
    static class HidlToAidlSessionAdapter implements ISession {
        Supplier<IBiometricsFace> mSession;
        int mUserId;
        Context mContext;
        Clock mClock;
        HidlToAidlCallbackConverter mHidlToAidlCallbackConverter;
        static final String TAG = "Session";
@@SESSION_CONSTRUCTOR@@
@@SESSION_CLOCK_CONSTRUCTOR@@
@@SET_CALLBACK@@
    }
    static class AidlSession {
        int mHalInterfaceVersion;
        ISession mSession;
        int mUserId;
        AidlResponseHandler mAidlResponseHandler;
@@AIDL_CONSTRUCTOR@@
    }
    static class Props { int sensorId; }
    static class FaceProvider { boolean getTestHalEnabled() { return false; } }
    static class Scheduler { Object getCurrentClient() { return null; } }
    static class FaceUtils {
        List<Integer> getBiometricsForUser(Context c, int user) { return List.of(); }
    }
    static class BiometricLogger {
        static Object ofUnknown(Context context, Object handler) { return null; }
    }
    static class FaceUpdateActiveUserClient {
        final Supplier<IBiometricsFace> supplier;
        final IntConsumer started;
        final int user;
        FaceUpdateActiveUserClient(Context c, Supplier<IBiometricsFace> s,
                IntConsumer cb, int userId, String tag, int sensorId, Object logger,
                Object biometricContext, boolean enrolled, Map<Integer, Long> ids) {
            supplier = s;
            started = cb;
            user = userId;
        }
        void start() {
            supplier.get().setActiveUser(user);
            started.accept(user);
        }
    }
    static class Sensor {
        IBiometricsFace mDaemon;
        AidlSession mSession;
        int mCurrentUserId = UserHandle.USER_NULL;
        static final String TAG = "Sensor";
        final FaceProvider mFaceProvider = new FaceProvider();
        final IntConsumer mUserStartedCallback = this::handleUserChanged;
        int reconnectCleanup;
        int authenticatorLoads;
        final Runnable mInternalCleanupAndGetFeatureRunnable = () -> reconnectCleanup++;
        Context getContext() { return new Context(); }
        Object getHandler() { return null; }
        Object getBiometricContext() { return null; }
        Props getSensorProperties() { return new Props(); }
        FaceUtils getFaceUtilsInstance() { return new FaceUtils(); }
        Map<Integer, Long> getAuthenticatorIds() { return new HashMap<>(); }
        Scheduler getScheduler() { return new Scheduler(); }
        AidlResponseHandler getAidlResponseHandler() {
            return new AidlResponseHandler(mCurrentUserId);
        }
        void scheduleLoadAuthenticatorIds() { authenticatorLoads++; }
@@GET_SESSION@@
@@GET_DAEMON@@
@@HANDLE_USER_CHANGED@@
@@CLIENT_METHOD@@
    }
    static void assertActivationAndChallenge(Sensor sensor, int user) {
        sensor.getFaceUpdateActiveUserClient(user).start();
        if (nextHal.activeUser != user) throw new AssertionError("User activation failed");
        sensor.getSession();
        if (nextHal.generateChallenge() != 123456789L) {
            throw new AssertionError("Enrollment challenge failed");
        }
    }
    public static void main(String[] args) {
        nextHal = new IBiometricsFace();
        Sensor sensor = new Sensor();
        if (args[0].equals("original")) {
            try {
                sensor.getFaceUpdateActiveUserClient(0).start();
            } catch (NullPointerException expected) {
                if (nextHal.callbackCount != 0) throw new AssertionError("Unexpected failure");
                System.out.println("Reproduced: user activation before any HIDL callback registration");
                return;
            }
            throw new AssertionError("Original source did not reproduce the failure");
        }
        assertActivationAndChallenge(sensor, 0);
        assertActivationAndChallenge(sensor, 10);
        assertActivationAndChallenge(sensor, 0);
        sensor.mDaemon = null;
        sensor.mSession = null;
        sensor.mCurrentUserId = UserHandle.USER_NULL;
        nextHal = new IBiometricsFace();
        assertActivationAndChallenge(sensor, 0);
        if (sensor.reconnectCleanup != 2 || sensor.authenticatorLoads != 2) {
            throw new AssertionError("Reconnect cleanup/authenticator loading changed");
        }
        nextHal = new IBiometricsFace();
        Sensor hardwareQueriedFirst = new Sensor();
        hardwareQueriedFirst.getIBiometricsFace();
        if (nextHal.callbackCount != 0) throw new AssertionError("Harness no longer matches upstream");
        assertActivationAndChallenge(hardwareQueriedFirst, 0);
        System.out.println("PASS: callback precedes activation; challenge, reconnect, user 0/10/0, cached daemon");
    }
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rom-root", type=Path, required=True)
    args = parser.parse_args()
    root = args.rom_root / "frameworks/base/services/core/java/com/android/server/biometrics/sensors/face"
    SENSOR = (root / "hidl/HidlToAidlSensorAdapter.java").read_text()
    SESSION = (root / "hidl/HidlToAidlSessionAdapter.java").read_text()
    AIDL = (root / "aidl/AidlSession.java").read_text()
    ORIGINAL = method(SENSOR, "private FaceUpdateActiveUserClient getFaceUpdateActiveUserClient(int userId)")
    FIXED = method(face_callback.transform(SENSOR.encode()).decode(),
                   "private FaceUpdateActiveUserClient getFaceUpdateActiveUserClient(int userId)")
    inputs = {
        "@@SESSION_CONSTRUCTOR@@": method(SESSION, "public HidlToAidlSessionAdapter(Context context"),
        "@@SESSION_CLOCK_CONSTRUCTOR@@": method(SESSION, "HidlToAidlSessionAdapter(Context context, Supplier<IBiometricsFace> session, int userId,"),
        "@@SET_CALLBACK@@": method(SESSION, "private void setCallback(AidlResponseHandler aidlResponseHandler)"),
        "@@AIDL_CONSTRUCTOR@@": method(AIDL, "public AidlSession(Context context"),
        "@@GET_SESSION@@": method(SENSOR, "AidlSession getSession()"),
        "@@GET_DAEMON@@": method(SENSOR, "private IBiometricsFace getIBiometricsFace()"),
        "@@HANDLE_USER_CHANGED@@": method(SENSOR, "void handleUserChanged(int newUserId)"),
    }
    harness = HARNESS
    for key, value in inputs.items():
        harness = harness.replace(key, value.replace("@NonNull ", ""))
    with tempfile.TemporaryDirectory(prefix="face-callback-java-") as d:
        for mode, client in [("original", ORIGINAL), ("fixed", FIXED)]:
            directory = Path(d) / mode
            directory.mkdir()
            java = directory / "FaceCallbackRegression.java"
            java.write_text(harness.replace("@@CLIENT_METHOD@@", client))
            subprocess.run(["java", "-m", "jdk.compiler/com.sun.tools.javac.Main", str(java)], check=True)
            subprocess.run(["java", "-cp", str(directory), "FaceCallbackRegression", mode], check=True)


if __name__ == "__main__":
    main()
