FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY app ./app

EXPOSE 8443 8090

CMD ["python", "-m", "app.gateway"]
