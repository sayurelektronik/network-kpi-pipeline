#!/bin/sh
# Load a week of history, then let cron take over.
set -e
network-kpi run --hours 168

# Cron starts jobs with an almost empty environment, so the connection string goes in the file.
# The source publishes at minute 5; minute 10 leaves some room.
umask 077
cat > /etc/cron.d/network-kpi <<CRON
NETWORK_KPI_DSN=$NETWORK_KPI_DSN
10 * * * * root /usr/local/bin/network-kpi run > /proc/1/fd/1 2>&1
CRON
exec cron -f
