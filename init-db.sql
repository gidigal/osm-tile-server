-- Initialize PostGIS extensions
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS hstore;

-- Grant permissions to renderer user
ALTER TABLE geometry_columns OWNER TO renderer;
ALTER TABLE spatial_ref_sys OWNER TO renderer;
