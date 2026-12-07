FROM python:3.12-slim

WORKDIR /app

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_ROOT_USER_ACTION=ignore \
    PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot/ bot/
COPY pytest.ini .

RUN mkdir -p /app/data && chmod 777 /app/data

ENV DATABASE_URL=sqlite:////app/data/bot.db

CMD ["python", "-m", "bot.main"]
