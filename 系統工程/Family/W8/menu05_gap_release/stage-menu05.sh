#!/bin/sh
# A private, unbound runtime. No source JSON, credentials or ledger files.
set -eu
umask 077
cd "$(dirname "$0")"
dest=${1:?pass a new absolute directory}
case "$dest" in /*) ;; *) exit 2 ;; esac
mkdir -m 700 "$dest"
mkdir "$dest/widget"
cp menu05_work_bridge.py on_demand_public.py menu05_gap_research.py \
   ../VALU_product_identity.json ../official_news.py "$dest/"
cp widget/menu05-work.html widget/menu05-bank.json "$dest/widget/"
printf '%s\n' 'mcp==1.29.0' > "$dest/requirements.txt"
