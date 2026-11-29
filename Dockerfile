FROM python:3.10-slim
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
COPY characters ./characters
RUN pip install --no-cache-dir . && useradd --create-home appuser && mkdir -p /app/data && chown appuser:appuser /app/data
USER appuser
EXPOSE 8000
CMD ["uvicorn", "holiday_characters.main:app", "--host", "0.0.0.0", "--port", "8000"]
