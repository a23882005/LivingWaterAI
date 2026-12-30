#!/bin/sh
# A private, unbound runtime. No source JSON, credentials or ledger files.
set -eu
umask 077
cd "$(dirname "$0")"
dest=${1:?pass a new absolute directory}
case "$dest" in /*) ;; *) exit 2 ;; esac
case "${2:-}" in ""|--in-work) ;; *) exit 2 ;; esac
sha256sum --quiet -c menu05-release.sha256
mkdir -m 700 "$dest"
if [ "${2:-}" = --in-work ]; then
    w8="$dest/runtime/core/系統工程/Family/W8"
    mkdir -p "$w8/widget"
    cp entries/arthur_menu_entry.py sources/Arthur_Menu05.py "$dest/"
    cp ../releases/menu01/v1.0.1/family_conversation_lease.py "$dest/"
    cp menu05_work_bridge.py on_demand_public.py menu05_gap_research.py \
       ../VALU_product_identity.json ../official_news.py "$w8/"
    cp widget/menu05-work.html widget/menu05-bank.json "$w8/widget/"
    # Restore only the previous 05 code in a separate directory. Never copy user data.
    base=76df5908634b409418964c3e087953de77f1753d
    rollback="$dest/rollback/runtime/core/系統工程/Family/W8"
    mkdir -p "$rollback"
    git show "$base:./entries/arthur_menu_entry.py" > "$dest/rollback/arthur_menu_entry.py"
    for file in on_demand_public.py menu05_gap_research.py; do
        git show "$base:./$file" > "$rollback/$file"
    done
    (cd "$dest" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
    exit 0
fi
mkdir "$dest/widget"
cp menu05_work_bridge.py on_demand_public.py menu05_gap_research.py \
   ../VALU_product_identity.json ../official_news.py "$dest/"
cp widget/menu05-work.html widget/menu05-bank.json "$dest/widget/"
printf '%s\n' 'mcp==1.29.0' > "$dest/requirements.txt"
