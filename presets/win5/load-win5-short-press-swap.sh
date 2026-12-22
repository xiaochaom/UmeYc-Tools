#!/bin/sh
set -eu
[ "$(/usr/bin/cat /sys/class/dmi/id/product_name)" = G1618-05 ] || exit 0
[ "$(/usr/bin/cat /sys/class/dmi/id/sys_vendor)" = GPD ] || exit 0
bus=org.shadowblip.InputPlumber
base=/org/shadowblip/InputPlumber/CompositeDevice
iface=org.shadowblip.Input.CompositeDevice
profile=/etc/inputplumber/profiles/win5-short-press-swap.yaml
attempt=0
while [ "$attempt" -lt 25 ]; do
    paths=$(/usr/bin/busctl --no-pager --list tree "$bus" 2>/dev/null) || paths=
    for path in $paths; do
        case "$path" in "$base"[0-9]*) ;; *) continue ;; esac
        id=${path#"$base"}
        case "$id" in ''|*[!0-9]*) continue ;; esac
        name=$(/usr/bin/busctl get-property "$bus" "$path" "$iface" Name 2>/dev/null) || continue
        [ "$name" = 's "GPD Win5"' ] || continue
        if /usr/bin/inputplumber device "$id" profile load "$profile" &&
           /usr/bin/inputplumber device "$id" profile path | /usr/bin/grep -Fq "$profile"; then
            echo "Loaded Win 5 short press swap for composite device $id"
            exit 0
        fi
    done
    attempt=$((attempt + 1))
    /usr/bin/sleep 1
done
echo 'Win 5 composite device not found or profile could not be loaded' >&2
exit 1
