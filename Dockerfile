FROM python:3.12-slim-bookworm

WORKDIR /app
RUN apt-get update && apt-get install --no-install-recommends -y libreoffice-calc \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --create-home --uid 10001 sheetmedic \
    && install -d -o sheetmedic -g sheetmedic /data
COPY requirements.txt requirements-web.txt ./
RUN pip install --no-cache-dir -r requirements-web.txt
COPY app.py application_repair.py chain_repair.py repair.py repair_first.py scoped_repair.py uploads.py workbooks.py \
    libreoffice_bridge.py plan_repair.py verified_repair.py official_eval.py official_data.py \
    official_engine.py eval.py report.py prepare_tasks.py sheetagent_adapter.py ./
COPY templates/ templates/
COPY static/ static/
COPY samples/freight-quote.xlsx samples/
USER sheetmedic
ENV SHEETMEDIC_ENGINE=libreoffice \
    SHEETMEDIC_STATE_PATH=/data/state.sqlite3 \
    SHEETMEDIC_SCRATCH_PATH=/data/calculation \
    SHEETMEDIC_SECURE_COOKIE=1 \
    SHEETMEDIC_RUNS_PER_HOUR=30 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080
EXPOSE 8080
CMD ["sh", "-ec", ": \"${SHEETMEDIC_SESSION_SECRET:?Set the session secret}\"; exec gunicorn --bind \"0.0.0.0:$PORT\" --workers 1 --threads 2 --timeout 170 'app:create_app()'"]
