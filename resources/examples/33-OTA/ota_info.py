# Read-only: inspect both firmware slots and the filesystem trial state.
import ota


def main():
    info = ota.info()
    print("Running:", info["booted_slot"], " Preferred:", info["preferred_slot"])
    for name, slot in zip(("A", "B"), info["slots"]):
        print("Slot %s: %s, firmware %d, tries left %d" %
              (name, slot["state_str"], slot["fw_version"], slot["tries_left"]))
    print("Boot confirmed:", info["confirmed"], " Pending firmware:", info["pending_update"])
    print("FS trial armed:", info["fs_trial"], " Trial boot:", info["fs_trial_boot"],
          " Revert pending:", info["fs_revert"])
    if info["legacy_spl"]:
        print("Legacy SPL: firmware trial boot and automatic rollback are unavailable.")


if __name__ == "__main__":
    main()
