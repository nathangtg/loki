import Foundation

// Register all checks here.
runSmokeChecks()
runCoreSafetyChecks()

if recordedFailures.isEmpty {
    print("All checks passed.")
    exit(0)
} else {
    print("\(recordedFailures.count) check(s) failed.")
    exit(1)
}
