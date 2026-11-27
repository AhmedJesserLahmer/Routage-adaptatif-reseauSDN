#!/bin/bash
# Vérification des prérequis du laboratoire SDN.
ok=0
say(){ printf "  %-42s %s\n" "$1" "$2"; }
echo "Prérequis :"
if command -v docker >/dev/null; then say "Docker" "$(docker --version | cut -d, -f1)"; else say "Docker" "ABSENT"; ok=1; fi
if docker compose version >/dev/null 2>&1; then say "Docker Compose v2" "$(docker compose version --short)"; else say "Docker Compose v2" "ABSENT"; ok=1; fi
if docker info >/dev/null 2>&1; then
  say "Démon Docker" "joignable"
  mem=$(docker info --format '{{.MemTotal}}'); say "Mémoire allouée à Docker" "$((mem/1024/1024)) MiB (recommandé ≥ 2900)"
  ovs=$(docker run --rm --privileged --pid=host alpine:3 sh -c 'nsenter -t 1 -m -- sh -c "test -d /sys/module/openvswitch && echo oui || (modprobe openvswitch 2>/dev/null && echo oui) || echo non"' 2>/dev/null)
  say "Module noyau openvswitch" "${ovs:-inconnu}"
  [ "$ovs" = "oui" ] || { echo "  -> sous Linux natif : sudo modprobe openvswitch"; ok=1; }
else say "Démon Docker" "INJOIGNABLE"; ok=1; fi
for p in 8080 8000 9090 3000; do
  if (exec 3<>/dev/tcp/127.0.0.1/$p) 2>/dev/null; then say "Port $p" "occupé (déjà lancé ?)"; else say "Port $p" "libre"; fi
done
exit $ok
