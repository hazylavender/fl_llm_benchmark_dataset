FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY pipeline.py ca_parliament_v2.py gbr_parliament.py us_congress.py postprocess.py biorxiv.py utils.py /app/
COPY tests /app/tests
RUN useradd --create-home --uid 10001 collector && mkdir /work && chown collector:collector /work
USER collector
WORKDIR /work
ENTRYPOINT ["python", "/app/pipeline.py"]
