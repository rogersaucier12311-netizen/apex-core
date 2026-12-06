# DEVICE SANITIZATION

What this replaces: Ghost Protocol §IX "Step 1: Data Sanitization
(5 minutes)", which is a BTRFS snapshot plus two `fusermount -u` calls,
followed by "delete all partitions, install fresh Windows, hard shutdown at
the country screen", claiming **"Zero forensic residue."**

**That claim is false and is retracted here.** Deleting a partition table
writes no overwrite. A fresh OS install overwrites the blocks the installer
happens to touch, not the ones it does not. On SSDs TRIM may eventually
erase cells, on a schedule the drive chooses; on the mechanical drives in
the same manifest it does not happen at all. There is no `nvme sanitize`,
no ATA Secure Erase, no `blkdiscard`, and no verification read in the
original procedure.

A buyer receiving a device sanitized that way can recover the previous
contents. If the device leaves your control, the previous contents are no
longer yours.

---

## The procedure that is worth claiming

Run steps in order, per device, and keep the output. **If you cannot
complete step 2, do not claim the device is sanitized.**

### 0. Decide whether you need this at all

- Device stays in your possession → this document does not apply.
- Device is sold or given away → apply all of it.
- Device is broken beyond boot → physical destruction (shred, drill,
  degauss for magnetic media) is the only honest option.

### 1. Inventory what was on it

List the volumes and note any that were never encrypted. A drive that held
plaintext at any point must be erased at the media level; there is no
shortcut.

### 2. Erase at the controller level

**NVMe:**

```bash
sudo nvme id-ctrl /dev/nvme0 | grep -i sanicap   # what the drive supports
sudo nvme sanitize /dev/nvme0 -a 2               # 2 = block erase
sudo nvme sanitize-log /dev/nvme0                # wait for "complete"
```

**SATA SSD / HDD — ATA Secure Erase** (must not be frozen):

```bash
sudo hdparm -I /dev/sdX | grep -i "not.*frozen"
sudo hdparm --user-master u --security-set-pass p /dev/sdX
sudo hdparm --user-master u --security-erase p /dev/sdX
```

**Encrypted volume, encrypted from first write:** destroying the key
(`cryptsetup luksErase`) is sufficient *and* fast. It is **not** sufficient
if the volume was encrypted later — the earlier plaintext is still on the
media.

### 3. Verify, and keep the evidence

```bash
sudo blkdiscard -f /dev/sdX          # where supported
sudo dd if=/dev/sdX bs=1M count=64 | xxd | grep -v '0000 0000'  # expect nothing
```

Record: device serial, the command run, the tool's completion status, the
date, and the verification output. One line per device in the resale log.

### 4. State what you did — exactly

Acceptable:

> Sanitized with `nvme sanitize` (block erase), completion verified in
> `nvme sanitize-log` on 2026-12-06. Fresh OS installed after.

Not acceptable:

> Zero forensic residue.

The second is a claim about the media that no procedure in this document
can support without a laboratory. Say what you ran, not what it proves.

---

## What the original procedure is still good for

- The BTRFS snapshot and `fusermount -u` calls are a reasonable way to get a
  filesystem into a consistent state before imaging. That is a
  **preparation** step, not sanitization.
- Hard shutdown at the OOBE country screen keeps the machine out of a
  half-configured state. That is a **convenience**, not a security
  property.

Both are fine. Neither erases anything.

## FOUNDER DECISION

Whether to keep the resale-and-sanitize workflow at all, or sell devices
as-is with the buyer responsible for the previous data. Both are
defensible; only the false claim is not. If the workflow stays, step 2 is
mandatory per device and the claim in any listing is limited to step 4.

See `SECURITY.md` §5 and `AUDIT_REPORT_2026-12-06.md` §5.3.
