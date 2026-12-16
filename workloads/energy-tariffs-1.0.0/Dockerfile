FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY app ./app

EXPOSE 8098

CMD ["python", "-m", "app.tariffs"]
