FROM python:3.11-slim

WORKDIR /app

COPY app ./app

USER 65534

CMD ["python", "-u", "app/compactor.py"]
