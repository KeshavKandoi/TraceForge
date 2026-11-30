FROM python:3.12.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY demo ./demo
USER 65534
CMD ["uvicorn", "demo.main:app", "--host", "0.0.0.0", "--port", "8001"]
