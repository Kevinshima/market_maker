#!/bin/bash
rsync -avz \
  --exclude='.venv' --exclude='venv' \
  --exclude='__pycache__' --exclude='*.pyc' \
  --exclude='logs/' \
  --exclude='*.db' --exclude='*.sqlite' --exclude='*.sqlite3' \
  --exclude='data/' \
  /home/kevi/market-maker/ \
  root@178.105.56.171:/root/market-maker/
ssh root@178.105.56.171 "systemctl restart market-maker"
echo "Deployed and restarted."
