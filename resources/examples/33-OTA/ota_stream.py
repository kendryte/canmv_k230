# Alternative to ota.apply_file: feed a signed package from a binary stream.
# Set PACKAGE to a .kota built for this board. Its trusted key must be provisioned.
import os
import ota

PACKAGE = None
CHUNK_SIZE = 32 * 1024


def install(stream, size):
    # Leaving the context without a successful commit aborts the session.
    with ota.Session(total_size=size, require_sig=True) as session:
        sent = 0
        while sent < size:
            chunk = stream.read(min(CHUNK_SIZE, size - sent))
            if not chunk:
                raise OSError("OTA package ended early")
            view = memoryview(chunk)
            offset = 0
            while offset < len(view):
                written = session.write(view[offset:])
                if written <= 0:
                    raise OSError("OTA session write made no progress")
                offset += written
                sent += written
        return session.commit()


def main():
    if not PACKAGE:
        print("Set PACKAGE to stream an update. Nothing was written.")
        return
    size = os.stat(PACKAGE)[6]
    if size <= 0:
        raise ValueError("Empty OTA package")
    with open(PACKAGE, "rb") as stream:
        result = install(stream, size)
    print("Committed to slot", result["target_slot"])
    if result["fs_deferred"]:
        print("Filesystem changes are pending until the target slot boots.")
    print("No reboot requested.")


if __name__ == "__main__":
    main()
