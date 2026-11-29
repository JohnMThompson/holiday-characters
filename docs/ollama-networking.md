# Linux Ollama networking

Native console uses OLLAMA_BASE_URL=http://127.0.0.1:11434. Container uses host.docker.internal (Docker host gateway). Inspect host gateway and choose a non-overlapping APP_SUBNET and unique APP_BRIDGE per host. On Loon the existing subnet is 172.18.0.0/16 and host gateway is 172.17.0.1. Before recreating the network, add a scoped UFW rule for br-holiday:

```sh
sudo ufw allow in on br-holiday from 172.18.0.0/16 to 172.17.0.1 port 11434 proto tcp comment 'Holiday Characters stable bridge'
docker compose down
docker compose up --build -d --wait
```

Ollama currently uses a systemd override OLLAMA_HOST=0.0.0.0:11434. This relies on host firewall protection; verify LAN access fails from another device, including IPv6 if applicable. Never expose the unauthenticated API publicly. Verify container access before removing the old dynamic bridge rule using sudo ufw status numbered and sudo ufw delete NUMBER. Do not copy these host-specific addresses to another machine without checking. No changes to HOID or Pileated are required for development.
