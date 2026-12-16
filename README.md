# Array Sentinel

Read-only Linux MD RAID inspection utility. Python 3.8+; no third-party dependencies.

```bash
python3 main.py --demo
python3 main.py --members
python3 main.py --detail md0
python3 main.py --watch --interval 3
python3 main.py --topology --events
python3 main.py --json
python3 main.py --report > raid-report.txt
```

Uses `/proc/mdstat`, `/sys/block/md*/md`, and optional `mdadm`, `lsblk`, and `journalctl`. Missing permissions or unavailable utilities can limit visibility. No array creation, repair, assembly, or other write operations are performed. Hardware RAID, ZFS and Btrfs RAID are outside scope. An optimal MD state does not establish physical disk health. RAID is not a backup. Demo data is synthetic. Exit status 0 means inspection completed, not that arrays are healthy. Kernel event inspection is limited to the last 2000 kernel journal entries of the current boot.

License: GPL-3.0-or-later.
