#!/usr/bin/env bash
# Reproduces every output shown in the slides. Run inside Linux/WSL from the repo folder:
#   bash demo.sh
# Uses its own disk image (demo.img) so your normal pyshell.img is never touched.
set -e
cd "$(dirname "$0")"
rm -f demo.img

echo "================ SESSION 1 ================"
python3 pysh.py --image demo.img <<'EOF'
sleep 30 &
sleep 31 &
jobs
pkill -STOP -f "sleep 31"
sleep 0.2
jobs
bg 2
kill 1
kill 2
sleep 1 &
sleep 2
sh -c 'ps -o pid,stat,cmd --ppid $PPID 2>/dev/null'
policy fcfs
submit -p 3 python3 work.py 1.5
submit -p 1 python3 work.py 0.5
submit -p 2 python3 work.py 1
schedule
policy priority
submit -p 3 python3 work.py 1.5
submit -p 1 python3 work.py 0.5
submit -p 2 python3 work.py 1
schedule
policy rr 0.25
submit -p 3 python3 work.py 1.5
submit -p 1 python3 work.py 0.5
submit -p 2 python3 work.py 1
schedule
policy fcfs
workers 3
submit sleep 1
submit sleep 1
submit sleep 1
submit sleep 1
submit sleep 1
submit sleep 1
schedule
fs cat /logs/job9.out
sleep 20 &
seq 1 100000 | wc -l
memstat
mempolicy best
seq 1 100000 | wc -c
memstat
kill 1
alias hi='echo hello from an alias'
hi
fs ls /
fs ls /logs
fsstat
exit
EOF

echo
echo "================ SESSION 2 (restart) ================"
python3 pysh.py --image demo.img <<'EOF'
history 8
alias
hi
fs cat /logs/jobs.log
fsstat
exit
EOF
