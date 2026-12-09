#!/bin/bash
set -e

mkdir -p /app

DB_SECRET=$(aws secretsmanager get-secret-value --secret-id amenity/db-credentials --query SecretString --output text --region us-east-1)
DB_USER=$(echo "$DB_SECRET" | jq -r .username)
DB_PASS=$(echo "$DB_SECRET" | jq -r .password)
APP_SECRET=$(aws secretsmanager get-secret-value --secret-id amenity/app-secret-key --query SecretString --output text --region us-east-1)
BEDROCK_KEY=$(aws secretsmanager get-secret-value --secret-id amenity/bedrock-api-key --query SecretString --output text --region us-east-1)
SERPER_KEY=$(aws secretsmanager get-secret-value --secret-id amenity/serper-api-key --query SecretString --output text --region us-east-1)
BEDROCK_STATIC_CREDS=$(aws secretsmanager get-secret-value --secret-id amenity/aws-bedrock-keys --query SecretString --output text --region us-east-1)
BEDROCK_STATIC_ACCESS_KEY_ID=$(echo "$BEDROCK_STATIC_CREDS" | jq -r .access_key_id)
BEDROCK_STATIC_SECRET_ACCESS_KEY=$(echo "$BEDROCK_STATIC_CREDS" | jq -r .secret_access_key)
PROD_DB_SECRET=$(aws secretsmanager get-secret-value --secret-id amenity/prod-db-credentials --query SecretString --output text --region us-east-1)
PROD_DB_HOST=$(echo "$PROD_DB_SECRET" | jq -r .host)
PROD_DB_PORT=$(echo "$PROD_DB_SECRET" | jq -r .port)
PROD_DB_DATABASE=$(echo "$PROD_DB_SECRET" | jq -r .database)
PROD_DB_USERNAME=$(echo "$PROD_DB_SECRET" | jq -r .username)
PROD_DB_PASSWORD=$(echo "$PROD_DB_SECRET" | jq -r .password)
# dqscan-only override (2026-09-24): amenity/prod-db-credentials' .database
# is mqproduction, title_matching's Movie Master schema -- movies_shows
# itself lives in moviemeasure on this same prod host. Hardcoded rather
# than a new secret field since it doesn't vary by deployment. See
# config.prod.yaml.
DQSCAN_PROD_DB_DATABASE=moviemeasure
# Read by dqscan (app/tasks/dqscan_task.py) when the Settings-page trigger's
# --env dev, same shape/secret as setup_dqscan.sh's dev DB pull for the host
# cron -- this is the container-side copy of that same secret.
DEV_DB_SECRET=$(aws secretsmanager get-secret-value --secret-id enttelligence-ai/dev-db-credentials --query SecretString --output text --region us-east-1)
DEV_DB_HOST=$(echo "$DEV_DB_SECRET" | jq -r .host)
DEV_DB_PORT=$(echo "$DEV_DB_SECRET" | jq -r .port)
DEV_DB_DATABASE=$(echo "$DEV_DB_SECRET" | jq -r .database)
DEV_DB_USERNAME=$(echo "$DEV_DB_SECRET" | jq -r .username)
DEV_DB_PASSWORD=$(echo "$DEV_DB_SECRET" | jq -r .password)
EXTERNAL_API_KEY=$(aws secretsmanager get-secret-value --secret-id amenity/external-api-key --query SecretString --output text --region us-east-1)
# /api/v1/lobby-check REUSES this same key (X_API_KEY below) -- no separate
# lobby-check secret. Bedrock auth for lobby-check also reuses BEDROCK_KEY
# below (amenity/bedrock-api-key), not the static AWS_ACCESS_KEY_ID/
# AWS_SECRET_ACCESS_KEY pair -- see app/lobby_check/extractor.py.
# Rotation pool for the Deleted Showtimes Check feature — one JSON secret
# holding all configured SerpApi keys, keyed "1".."13" (slot 1 is the
# legacy single key). Add more slots here (and in app/config.py) if more
# keys are added later; a missing slot in the JSON just yields an empty
# string, which Settings.SERPAPI_API_KEYS filters out.
SERPAPI_KEYS_JSON=$(aws secretsmanager get-secret-value --secret-id amenity/serpapi-api-keys --query SecretString --output text --region us-east-1)
SERPAPI_API_KEY=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."1" // ""')
SERPAPI_API_KEY_2=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."2" // ""')
SERPAPI_API_KEY_3=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."3" // ""')
SERPAPI_API_KEY_4=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."4" // ""')
SERPAPI_API_KEY_5=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."5" // ""')
SERPAPI_API_KEY_6=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."6" // ""')
SERPAPI_API_KEY_7=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."7" // ""')
SERPAPI_API_KEY_8=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."8" // ""')
SERPAPI_API_KEY_9=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."9" // ""')
SERPAPI_API_KEY_10=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."10" // ""')
SERPAPI_API_KEY_11=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."11" // ""')
SERPAPI_API_KEY_12=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."12" // ""')
SERPAPI_API_KEY_13=$(echo "$SERPAPI_KEYS_JSON" | jq -r '."13" // ""')
# Site-verification step's scrape.do token(s) (see docs/plans/2026-09-23-
# deleted-showtimes-site-verification-design.md) — same rotation-pool JSON
# secret shape as amenity/serpapi-api-keys above, keyed "1".."3".
SCRAPE_DO_TOKENS_JSON=$(aws secretsmanager get-secret-value --secret-id amenity/scrape-do-tokens --query SecretString --output text --region us-east-1)
SCRAPE_DO_TOKEN=$(echo "$SCRAPE_DO_TOKENS_JSON" | jq -r '."1" // ""')
SCRAPE_DO_TOKEN_2=$(echo "$SCRAPE_DO_TOKENS_JSON" | jq -r '."2" // ""')
SCRAPE_DO_TOKEN_3=$(echo "$SCRAPE_DO_TOKENS_JSON" | jq -r '."3" // ""')

cat > /app/.env.prod <<EOF
DATABASE_URL=postgresql://${DB_USER}:${DB_PASS}@amenity-db.critf4jd3ef7.us-east-1.rds.amazonaws.com:5432/amenitydb
SECRET_KEY=${APP_SECRET}
BEDROCK_REGION=us-east-1
BEDROCK_MODEL_ID=mistral.mistral-large-3-675b-instruct
BEDROCK_API_KEY=${BEDROCK_KEY}
AI_TRIGGER_MODE=on
REDIS_URL=redis://redis:6379/0
BEDROCK_CACHE_TTL_DAYS=30
MAX_BATCH_ROWS=10000
JOB_TTL_HOURS=24
TRACK_C_MIN_LEN=4
CIRCUIT_MATCH_MIN_JACCARD=0.5
VESPA_URL=http://vespa:8080
SEMANTIC_SEARCH_ENABLED=true
EMBEDDING_MODEL_ID=cohere.embed-multilingual-v3
CLAUDE_SANDBOX_URL=http://claude-sandbox:3100
CLAUDE_SANDBOX_URL_INTL=http://claude-sandbox-intl:3100
AGENTIC_INTL_V1_USE_INTL_SANDBOX=false
AGENTIC_INTL_V2_RERANK_ENABLED=true
AGENTIC_INTL_V2_COUNTRY_GUARDRAIL_MODE=enforce
SERPER_API_KEY=${SERPER_KEY}
AGENTIC_TITLE_MATCH_ENABLED=true
AGENTIC_USE_BEDROCK=true
AGENTIC_CLAUDE_MODEL=us.anthropic.claude-sonnet-5
AGENTIC_TIMEOUT_SECONDS=150
AGENTIC_BATCH_MAX_CONCURRENCY=4
AGENTIC_BATCH_S3_BUCKET=erica-datastore
AGENTIC_BATCH_S3_REGION=us-east-1
CLAUDE_CODE_USE_BEDROCK=1
AWS_REGION=us-east-1
AWS_DEFAULT_REGION=us-east-1
AWS_ACCESS_KEY_ID=${BEDROCK_STATIC_ACCESS_KEY_ID}
AWS_SECRET_ACCESS_KEY=${BEDROCK_STATIC_SECRET_ACCESS_KEY}
PROD_DB_HOST=${PROD_DB_HOST}
PROD_DB_PORT=${PROD_DB_PORT}
PROD_DB_DATABASE=${PROD_DB_DATABASE}
PROD_DB_USERNAME=${PROD_DB_USERNAME}
PROD_DB_PASSWORD=${PROD_DB_PASSWORD}
DQSCAN_PROD_DB_DATABASE=${DQSCAN_PROD_DB_DATABASE}
DEV_DB_HOST=${DEV_DB_HOST}
DEV_DB_PORT=${DEV_DB_PORT}
DEV_DB_DATABASE=${DEV_DB_DATABASE}
DEV_DB_USERNAME=${DEV_DB_USERNAME}
DEV_DB_PASSWORD=${DEV_DB_PASSWORD}
EXTERNAL_API_ENABLED=true
X_API_KEY=${EXTERNAL_API_KEY}
LOBBY_CHECK_ENABLED=true
LOBBY_CHECK_MODEL_ID=qwen.qwen3-vl-235b-a22b
LOBBY_CHECK_ALLOWED_URL_HOSTS=mm-intelligence.s3.amazonaws.com
LOBBY_CHECK_MAX_BATCH_ROWS=500
LOBBY_CHECK_MAX_CONCURRENCY=4
LOBBY_CHECK_TIMEOUT_SECONDS=90
LOBBY_CHECK_ROW_MAX_ATTEMPTS=3
LOBBY_CHECK_JOB_TTL_HOURS=72
SERPAPI_API_KEY=${SERPAPI_API_KEY}
SERPAPI_API_KEY_2=${SERPAPI_API_KEY_2}
SERPAPI_API_KEY_3=${SERPAPI_API_KEY_3}
SERPAPI_API_KEY_4=${SERPAPI_API_KEY_4}
SERPAPI_API_KEY_5=${SERPAPI_API_KEY_5}
SERPAPI_API_KEY_6=${SERPAPI_API_KEY_6}
SERPAPI_API_KEY_7=${SERPAPI_API_KEY_7}
SERPAPI_API_KEY_8=${SERPAPI_API_KEY_8}
SERPAPI_API_KEY_9=${SERPAPI_API_KEY_9}
SERPAPI_API_KEY_10=${SERPAPI_API_KEY_10}
SERPAPI_API_KEY_11=${SERPAPI_API_KEY_11}
SERPAPI_API_KEY_12=${SERPAPI_API_KEY_12}
SERPAPI_API_KEY_13=${SERPAPI_API_KEY_13}
DELETED_SHOWTIME_S3_BUCKET=erica-datastore
DELETED_SHOWTIME_S3_REGION=us-east-1
DELETED_SHOWTIME_MAX_ROWS=1000
DELETED_SHOWTIME_JOB_TTL_HOURS=720
DELETED_SHOWTIME_ABORT_AFTER=5
SCRAPE_DO_TOKEN=${SCRAPE_DO_TOKEN}
SCRAPE_DO_TOKEN_2=${SCRAPE_DO_TOKEN_2}
SCRAPE_DO_TOKEN_3=${SCRAPE_DO_TOKEN_3}
# Matches celery-deleted-showtimes-worker's hardcoded --concurrency=4
# (docker-compose.prod.yml) for the same reason that worker's own comment
# documents (2026-09-11 incident): a semaphore cap smaller than the worker
# pool starves tasks past its acquire timeout even when nothing upstream is
# actually failing. Raise both together if scrape.do's real plan limits
# turn out to allow more.
SCRAPE_DO_MAX_CONCURRENCY=4
CALENDAR_EXTRACT_ENABLED=true
CALENDAR_EXTRACT_MODEL_ID=mistral.mistral-large-3-675b-instruct
CALENDAR_EXTRACT_S3_BUCKET=erica-datastore
CALENDAR_EXTRACT_S3_REGION=us-east-1
CALENDAR_EXTRACT_JOB_TTL_HOURS=720
CALENDAR_EXTRACT_VISION_MODEL_ID=us.anthropic.claude-sonnet-5-5
CALENDAR_EXTRACT_TIMEOUT_SECONDS=240
EOF

chmod 600 /app/.env.prod
echo "setup_env done"
