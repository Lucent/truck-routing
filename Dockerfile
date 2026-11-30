# 3.14 is the newest Python ortools publishes wheels for (3.15 has none yet)
# python-crfsuite (under usaddress) ships no wheel either; compile it in a throwaway stage
FROM python:3.14-slim AS wheels
RUN apt-get update && apt-get install -y --no-install-recommends build-essential
COPY requirements.txt .
RUN pip wheel --no-cache-dir -w /wheels -r requirements.txt

FROM python:3.14-slim
COPY requirements.txt .
RUN --mount=type=bind,from=wheels,source=/wheels,target=/wheels \
    pip install --no-cache-dir --no-index --find-links /wheels -r requirements.txt

WORKDIR /app
# reference data first: it changes rarely and is most of the image
COPY osm/valhalla/tiles osm/valhalla/tiles
COPY tiles tiles
COPY data/addresses.parquet data/backdrop.json data/
COPY static static
COPY tools tools
EXPOSE 80
CMD ["python", "tools/web.py", "/app/jobs/current", "80"]
