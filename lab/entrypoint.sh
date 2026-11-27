#!/bin/bash
# Démarre Open vSwitch (datapath noyau, module intégré au noyau de la VM Docker).
# ovs-ctl n'est pas utilisé : il tente un modprobe qui échoue quand le module est intégré.
set -e
mkdir -p /var/run/openvswitch /var/log/openvswitch /etc/openvswitch
DB=/etc/openvswitch/conf.db
[ -f "$DB" ] || ovsdb-tool create "$DB" /usr/share/openvswitch/vswitch.ovsschema
pkill -x ovs-vswitchd 2>/dev/null || true
pkill -x ovsdb-server 2>/dev/null || true
rm -f /var/run/openvswitch/*.pid /var/run/openvswitch/db.sock
ovsdb-server "$DB" --remote=punix:/var/run/openvswitch/db.sock \
  --pidfile --detach --log-file=/var/log/openvswitch/ovsdb-server.log
ovs-vsctl --no-wait init
ovs-vswitchd --pidfile --detach --log-file=/var/log/openvswitch/ovs-vswitchd.log
ovs-vsctl --version | head -1
mn -c >/dev/null 2>&1 || true
echo "[lab] Open vSwitch prêt – contrôleur attendu sur ${CONTROLLER_IP}:${CONTROLLER_PORT}"
exec "$@"
