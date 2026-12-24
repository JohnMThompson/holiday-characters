# Pileated campaign scheduler

These are the operator-installed artifacts for Days Before Christmas 2026. The release poller deploys the application image. Campaign activation is controlled independently by the host timer.

Install the script at `/usr/local/lib/holiday-characters/campaign-tick.sh` as root:root mode 0755. Install the two units under `/etc/systemd/system` as root:root mode 0644. Validate with `bash -n` and `systemd-analyze verify`, then reload systemd. Enable the timer only for an approved campaign. Inspect the next tick with `systemctl list-timers --all --full holiday-characters-campaign.timer`. Use `sudo systemctl disable --now holiday-characters-campaign.timer` to stop future ticks and remove startup enablement.

The script reads the running container's SMS allowlist, filters for active enrollment, and invokes the campaign delivery function. Starting the service directly during an open window can send live messages. A tick outside a manifest window sends nothing. The timer ends on December 28, 2026 in America/Chicago. Review the timer alongside the manifest for any later campaign.
