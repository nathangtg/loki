import Foundation

// Register all checks here.
runSmokeChecks()
runCoreSafetyChecks()
runLocalAPIChecks()
runModelSelectionChecks()
runAXLocatorChecks()
runApprovalChecks()
await runVoiceStreamChecks()

if recordedFailures.isEmpty {
    print("All checks passed.")
    exit(0)
} else {
    print("\(recordedFailures.count) check(s) failed.")
    exit(1)
}
