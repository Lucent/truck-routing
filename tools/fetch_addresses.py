"""Download Overture Maps address points for East Tennessee into data/addresses.parquet.
Only a bounding box is sent; no delivery addresses leave this machine."""
import duckdb, sys
REL = sys.argv[1] if len(sys.argv) > 1 else "2026-11-18.0"
con = duckdb.connect()
con.execute("INSTALL httpfs; LOAD httpfs; INSTALL spatial; LOAD spatial; SET s3_region='us-west-2';")
con.execute(f"""
COPY (
  SELECT number, street, unit, postcode, postal_city,
         address_levels[1].value AS state, address_levels[2].value AS city,
         ST_X(geometry) AS lon, ST_Y(geometry) AS lat
  FROM read_parquet('s3://overturemaps-us-west-2/release/{REL}/theme=addresses/type=address/*', hive_partitioning=1)
  WHERE country = 'US'
    AND bbox.xmin BETWEEN -85.0 AND -82.9
    AND bbox.ymin BETWEEN 35.3 AND 36.6
) TO 'data/addresses.parquet' (FORMAT parquet)
""")
print(con.execute("SELECT count(*), count(DISTINCT postcode) FROM 'data/addresses.parquet'").fetchall())
print(con.execute("SELECT state, count(*) FROM 'data/addresses.parquet' GROUP BY 1 ORDER BY 2 DESC LIMIT 5").fetchall())
