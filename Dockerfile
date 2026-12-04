ARG BASE_IMAGE=public.ecr.aws/docker/library/python:3.12-slim
FROM ${BASE_IMAGE}

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATASET_PATH=/app/data/dataset.json

COPY . /app

EXPOSE 8080
CMD ["python", "-m", "service.main"]
