#!/usr/bin/env bash
# Demonstrates service unavailability (Docker Compose): stops payment, places an order, restores payment.
set -euo pipefail
docker compose stop payment-service
echo "payment-service stopped. Place an order in the dashboard; an incident opens after consecutive failed readiness checks."
read -r -p "Press Enter to restore payment-service..." _
docker compose start payment-service
