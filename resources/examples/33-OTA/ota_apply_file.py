# Set this to a signed .kota package built for this board, e.g. "/sdcard/update.kota".
# The board must already have the matching trusted public key.
import ota

PACKAGE = None


def main():
    if not PACKAGE:
        print("Set PACKAGE to install an update. Nothing was written.")
        return

    last_percent = -1

    def progress(state):
        nonlocal last_percent
        total = state["total_size"]
        if total:
            percent = state["bytes_received"] * 100 // total
            if percent != last_percent:
                print("Received: %d%%" % percent)
                last_percent = percent

    result = ota.apply_file(PACKAGE, require_sig=True, callback=progress)
    print("Committed to slot", result["target_slot"])
    if result["fs_deferred"]:
        print("Filesystem changes will be installed on the target slot's first boot.")
    print("No reboot requested. Inspect ota.info() before rebooting into the update.")


if __name__ == "__main__":
    main()
