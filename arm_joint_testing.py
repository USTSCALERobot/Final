#!/usr/bin/env python3
"""
xArm joint test: exercises every axis one at a time and reports pass/fail.

Works with xArm5 / xArm6 / xArm7 (axis count is read from the controller).
For each joint the script:
  1. moves +DELTA from the starting angle, checks the arm reached it
  2. moves -DELTA from the starting angle, checks again
  3. returns to the starting angle
and checks error/warning codes after every move.

Usage:
    python test_all_joints.py 192.168.1.113
    python test_all_joints.py 192.168.1.113 --delta 8 --speed 15
    python test_all_joints.py 192.168.1.113 --joints 1 2 3     # subset
    python test_all_joints.py 192.168.1.113 -y                 # skip prompt

SAFETY: clear the workspace first. The arm moves each joint a few degrees
around its CURRENT pose, so start from a pose with room on both sides of
every joint (not at a joint limit, not near the table or other objects).
Keep the e-stop within reach. Ctrl+C triggers an emergency stop.
"""
import argparse
import sys
import time

from xarm.wrapper import XArmAPI

TOLERANCE_DEG = 1.0     # max allowed |target - actual| after a move
MAX_TEMP_C = 60         # warn above this joint temperature
SETTLE_S = 0.3          # pause after each move before reading back


def parse_args():
    p = argparse.ArgumentParser(description="Test all joints of an xArm.")
    p.add_argument("ip", help="Arm IP address, e.g. 192.168.1.113")
    p.add_argument("--delta", type=float, default=10.0,
                   help="Degrees to move each side of the start angle (default 10)")
    p.add_argument("--speed", type=float, default=20.0,
                   help="Joint speed in deg/s (default 20, keep it low)")
    p.add_argument("--acc", type=float, default=100.0,
                   help="Joint acceleration in deg/s^2 (default 100)")
    p.add_argument("--joints", type=int, nargs="+",
                   help="Only test these joint numbers (1-based)")
    p.add_argument("-y", "--yes", action="store_true",
                   help="Skip the confirmation prompt")
    return p.parse_args()


def check_ok(arm, label):
    """Return (ok, message) based on the arm's error/warn state."""
    if arm.has_err_warn:
        return False, f"{label}: error={arm.error_code} warn={arm.warn_code}"
    return True, ""


def read_angles(arm):
    code, angles = arm.get_servo_angle(is_radian=False)
    if code != 0:
        raise RuntimeError(f"get_servo_angle failed with code {code}")
    return angles


def move_joint(arm, joint, target, speed, acc):
    """Move a single joint (1-based) to an absolute angle in degrees."""
    code = arm.set_servo_angle(servo_id=joint, angle=target, speed=speed,
                               mvacc=acc, wait=True, is_radian=False)
    time.sleep(SETTLE_S)
    return code


def preflight(arm):
    print(f"Firmware: {arm.version}")
    print(f"Axes: {arm.axis}   Device type: {arm.device_type}")

    arm.clean_warn()
    arm.clean_error()
    arm.motion_enable(enable=True)
    arm.set_mode(0)
    arm.set_state(0)
    time.sleep(0.5)

    if arm.has_err_warn:
        print(f"ERROR: arm reports error={arm.error_code} warn={arm.warn_code} "
              "even after clearing. Resolve this before testing.")
        return False

    temps = arm.temperatures
    volts = arm.voltages
    print(f"Joint temps (C): {temps}")
    print(f"Joint voltages (V): {volts}")
    if temps and max(temps[:arm.axis]) > MAX_TEMP_C:
        print(f"WARNING: a joint is above {MAX_TEMP_C} C. Let the arm cool first.")
        return False
    return True


def test_joint(arm, joint, start, delta, speed, acc):
    """Test one joint. Returns a result dict."""
    idx = joint - 1
    base = start[idx]
    result = {"joint": joint, "start": base, "errors": [], "max_err": 0.0}

    for name, target in (("+", base + delta), ("-", base - delta), ("home", base)):
        code = move_joint(arm, joint, target, speed, acc)
        if code != 0:
            result["errors"].append(f"move {name} returned code {code}")
            break

        ok, msg = check_ok(arm, f"after move {name}")
        if not ok:
            result["errors"].append(msg)
            break

        actual = read_angles(arm)[idx]
        err = abs(actual - target)
        result["max_err"] = max(result["max_err"], err)
        print(f"  J{joint} {name:>4}: target {target:8.2f}  actual {actual:8.2f}  "
              f"err {err:5.2f} deg")
        if err > TOLERANCE_DEG:
            result["errors"].append(
                f"move {name}: position error {err:.2f} deg > {TOLERANCE_DEG}")

    result["currents"] = list(arm.currents[:arm.axis]) if arm.currents else []
    result["temps"] = list(arm.temperatures[:arm.axis]) if arm.temperatures else []
    result["passed"] = not result["errors"]
    return result


def main():
    args = parse_args()

    arm = XArmAPI(args.ip, is_radian=False)
    if not arm.connected:
        print(f"Could not connect to {args.ip}")
        sys.exit(1)

    try:
        if not preflight(arm):
            sys.exit(1)

        joints = args.joints or list(range(1, arm.axis + 1))
        bad = [j for j in joints if not 1 <= j <= arm.axis]
        if bad:
            print(f"Invalid joint numbers {bad}; this arm has {arm.axis} axes.")
            sys.exit(1)

        start = read_angles(arm)
        print("Start pose (deg): " + ", ".join(f"{a:.2f}" for a in start[:arm.axis]))
        print(f"\nPlan: joints {joints}, +/-{args.delta} deg, {args.speed} deg/s")

        if not args.yes:
            print("\nClear the workspace and keep the e-stop in reach.")
            if input("Type 'go' to start: ").strip().lower() != "go":
                print("Aborted.")
                return

        results = []
        for j in joints:
            print(f"\nTesting joint {j}")
            res = test_joint(arm, j, start, args.delta, args.speed, args.acc)
            results.append(res)
            if not res["passed"]:
                # Stop on first failure so a bad joint is not driven further.
                print(f"  FAILED: {'; '.join(res['errors'])}")
                break

        # Summary
        print("\n" + "=" * 50)
        print(f"{'Joint':<7}{'Result':<8}{'Max err (deg)':<15}Notes")
        for r in results:
            print(f"J{r['joint']:<6}{'PASS' if r['passed'] else 'FAIL':<8}"
                  f"{r['max_err']:<15.2f}{'; '.join(r['errors'])}")
        untested = [j for j in joints if j not in [r['joint'] for r in results]]
        if untested:
            print(f"Not tested (stopped after failure): {untested}")
        if results and results[-1]["temps"]:
            print(f"Final joint temps (C): {results[-1]['temps']}")
        all_pass = results and all(r["passed"] for r in results) and not untested
        print("OVERALL: " + ("PASS" if all_pass else "FAIL"))

    except KeyboardInterrupt:
        print("\nInterrupted: emergency stop.")
        arm.emergency_stop()
    finally:
        try:
            arm.disconnect()
        except Exception:
            pass


if __name__ == "__main__":
    main()
