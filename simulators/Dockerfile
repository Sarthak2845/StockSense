FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app/simulators
COPY api/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY simulators/channel.py simulators/send.py ./
RUN useradd --system app && mkdir /data && chown app /data
USER app
CMD ["uvicorn", "channel:app", "--host", "0.0.0.0", "--port", "8010"]
