# Laboratoire : Mininet 2.3 + Open vSwitch 2.17 + outils de trafic (Ubuntu 22.04)
FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      mininet openvswitch-switch iproute2 iputils-ping net-tools ethtool \
      iperf3 hping3 curl tcpdump python3 python3-requests python3-numpy python3-matplotlib \
      procps psmisc kmod ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /lab
COPY . /lab
RUN chmod +x /lab/entrypoint.sh /lab/*.sh 2>/dev/null || true

ENV CONTROLLER_IP=192.168.11.10 CONTROLLER_PORT=6653 \
    API_URL=http://192.168.11.10:8080/api/v1

ENTRYPOINT ["/lab/entrypoint.sh"]
CMD ["sleep", "infinity"]
