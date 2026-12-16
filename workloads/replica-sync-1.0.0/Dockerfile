FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY app ./app

USER 65534

EXPOSE 9000 9001

ENTRYPOINT ["python", "-m", "app.replica_sync"]
