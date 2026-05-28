#!/usr/bin/env bash
# EC2 setup + deploy script for GI Council RAG
# Run once on a fresh Ubuntu 24.04 t3.micro instance.
# Usage: bash deploy.sh

set -euo pipefail

APP_DIR="/opt/gicouncil-rag"
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"   # local: project root

echo "=== 1. System packages ==="
sudo apt-get update -qq
sudo apt-get install -y docker.io docker-compose-plugin nginx certbot python3-certbot-nginx git curl

sudo systemctl enable --now docker
sudo usermod -aG docker ubuntu || true   # allow ubuntu user to run docker

echo "=== 2. Copy app to EC2 ==="
# Run this block from your LOCAL machine, not the EC2:
# rsync -avz --exclude '.git' --exclude 'data/raw' \
#   ./ ubuntu@<EC2_IP>:/opt/gicouncil-rag/
# Then SSH in and run: cd /opt/gicouncil-rag && bash infra/deploy.sh --start

echo "=== 3. Build image ==="
cd "$APP_DIR"
docker build -t gicouncil-rag-api:latest .

echo "=== 4. Start containers ==="
docker compose -f docker-compose.prod.yml up -d

echo "=== 5. Nginx ==="
sudo cp infra/nginx.conf /etc/nginx/sites-available/gicouncil-rag
sudo ln -sf /etc/nginx/sites-available/gicouncil-rag /etc/nginx/sites-enabled/gicouncil-rag
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx

echo ""
echo "Done! App running at http://$(curl -s http://169.254.169.254/latest/meta-data/public-ipv4)"
echo ""
echo "To add HTTPS (once you have a domain pointing to this IP):"
echo "  sudo certbot --nginx -d yourdomain.com"
