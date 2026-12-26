#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# SSYtDl Private Media API — One-Click Heroku Deployment Script
# ==============================================================================

echo "=========================================================="
echo "  Deploying SSYtDl Private API to Heroku Container Stack  "
echo "=========================================================="

if ! command -v heroku >/dev/null 2>&1; then
    echo "ERROR: Heroku CLI is not installed."
    echo "Please install it from: https://devcenter.heroku.com/articles/heroku-cli"
    exit 1
fi

if ! command -v docker >/dev/null 2>&1; then
    echo "ERROR: Docker is not installed or not in PATH."
    echo "Please install Docker Desktop and start it: https://www.docker.com/"
    exit 1
fi

if ! docker info >/dev/null 2>&1; then
    echo "ERROR: Docker daemon is not running. Please start Docker Desktop and retry."
    exit 1
fi

read -rp "Enter Heroku App Name (leave blank for random name): " USER_APP_NAME
if [ -z "${USER_APP_NAME}" ]; then
    APP_NAME="ssytdl-api-$RANDOM"
else
    APP_NAME="${USER_APP_NAME}"
fi

echo "Using Heroku App Name: ${APP_NAME}"

# Generate 32-byte hex secret key if openssl is available, or use urandom fallback
if command -v openssl >/dev/null 2>&1; then
    GENERATED_KEY="$(openssl rand -hex 32)"
else
    GENERATED_KEY="$(head -c 32 /dev/urandom | xxd -p | head -c 64)"
fi

read -rp "Enter Private API Key (press Enter to auto-generate): " INPUT_KEY
PRIVATE_API_KEY="${INPUT_KEY:-$GENERATED_KEY}"

read -rp "Enter YouTube Data API v3 Key (optional, press Enter to skip): " YT_KEY
YOUTUBE_DATA_API_KEY="${YT_KEY:-}"

echo ""
echo "Logging into Heroku and Container Registry..."
heroku container:login

echo "Creating Heroku app on container stack..."
heroku create "${APP_NAME}" --stack=container || echo "App might already exist, proceeding..."

echo "Configuring environment variables on Heroku..."
heroku config:set -a "${APP_NAME}" \
  APP_ENV=production \
  PRIVATE_API_KEY="${PRIVATE_API_KEY}" \
  YOUTUBE_DATA_API_KEY="${YOUTUBE_DATA_API_KEY}" \
  ALLOWED_MEDIA_HOSTS="" \
  ENABLE_AUTHORIZED_YTDLP_METADATA=false \
  ENABLE_AUTHORIZED_YTDLP_DOWNLOAD=false \
  MAX_UPLOAD_SIZE_MB=100 \
  MAX_TOTAL_STORAGE_MB=350 \
  MAX_CONCURRENT_JOBS=2 \
  JOB_RETENTION_SECONDS=1800

echo "Building and pushing Docker image to Heroku..."
heroku container:push web -a "${APP_NAME}"

echo "Releasing web container on Heroku..."
heroku container:release web -a "${APP_NAME}"

echo ""
echo "=========================================================="
echo "  SUCCESS! Your Private API is Deployed on Heroku!        "
echo "=========================================================="
echo "API Base URL: https://${APP_NAME}.herokuapp.com"
echo "Private API Key: ${PRIVATE_API_KEY}"
echo ""
echo "Update your PHP site's api-config.php with:"
echo "----------------------------------------------------------"
echo "  'api_base_url' => 'https://${APP_NAME}.herokuapp.com',"
echo "  'api_key'      => '${PRIVATE_API_KEY}',"
echo "----------------------------------------------------------"
echo ""
echo "Testing health endpoint..."
curl -sS -H "X-API-Key: ${PRIVATE_API_KEY}" "https://${APP_NAME}.herokuapp.com/api/v1/health" || true
echo ""
echo "To view live server logs, run:"
echo "  heroku logs --tail -a ${APP_NAME}"
echo "=========================================================="
