#!/bin/bash
set -e

# Wait for PostgreSQL to be ready
echo "Waiting for PostgreSQL..."
until PGPASSWORD=$DATABASE_PASSWORD psql -h "$DATABASE_HOST" -U "$DATABASE_USER" -d "$DATABASE_NAME" -c '\q'; do
  echo "PostgreSQL is unavailable - sleeping"
  sleep 2
done

echo "PostgreSQL is up - continuing"

# Generate mapnik.xml with correct database settings
if [ ! -f /home/renderer/openstreetmap-carto/mapnik.xml ]; then
    echo "Generating mapnik.xml with database connection settings..."
    cd /home/renderer/openstreetmap-carto
    
    # Update project.mml to add database connection parameters after "type: postgis"
    sed -i '/osm2pgsql: &osm2pgsql/,/extent:/ {
        /type: "postgis"/a\    host: "'"$DATABASE_HOST"'"\n    user: "'"$DATABASE_USER"'"\n    password: "'"$DATABASE_PASSWORD"'"
    }' project.mml
    
    # Generate mapnik.xml (warnings go to stderr, so they won't corrupt the file)
    carto project.mml > mapnik.xml
    
    echo "mapnik.xml generated successfully!"
    echo "First line check:"
    head -1 mapnik.xml
fi

# Download external data if not already done
if [ ! -f /home/renderer/openstreetmap-carto/.external_data_loaded ]; then
    echo "Downloading external data (shapefiles, coastlines, etc.)..."
    cd /home/renderer/openstreetmap-carto
    sudo -u _renderd PGPASSWORD=$DATABASE_PASSWORD scripts/get-external-data.py \
        --database "$DATABASE_NAME" \
        --host "$DATABASE_HOST" \
        --user "$DATABASE_USER"
    touch /home/renderer/openstreetmap-carto/.external_data_loaded
    echo "External data download completed!"
fi

# Check if data needs to be imported
if [ ! -f /var/cache/renderd/.data_imported ]; then
    echo "Checking for OSM data to import..."
    
    # Try to load from current_map.json
    if [ -f /data/current_map.json ]; then
        OSM_FILENAME=$(jq -r '.filename' /data/current_map.json)
        OSM_FILE="/data/$OSM_FILENAME"
        
        if [ -f "$OSM_FILE" ]; then
            echo "Importing OSM data from $OSM_FILE (from current_map.json)..."
        else
            echo "OSM file $OSM_FILE specified in current_map.json not found!"
			unset OSM_FILE
        fi
    else
        echo "No current_map.json found. Checking for any .osm.pbf files..."
        if ls /data/*.osm.pbf 1> /dev/null 2>&1; then
            OSM_FILE=$(ls /data/*.osm.pbf | head -1)
            echo "Importing OSM data from $OSM_FILE..."
        else
            echo "No OSM data found in /data directory."
        fi
    fi
	if [ -v OSM_FILE ]; then
        sudo -u _renderd osm2pgsql -d "$DATABASE_NAME" \
            -H "$DATABASE_HOST" \
            -U "$DATABASE_USER" \
            --create --slim -G --hstore \
            --tag-transform-script /home/renderer/openstreetmap-carto/openstreetmap-carto.lua \
            -C 2500 --number-processes 1 \
            -S /home/renderer/openstreetmap-carto/openstreetmap-carto.style \
            "$OSM_FILE"
        
        echo "Creating indexes..."
        PGPASSWORD=$DATABASE_PASSWORD psql -h "$DATABASE_HOST" -U "$DATABASE_USER" -d "$DATABASE_NAME" \
            -f /home/renderer/openstreetmap-carto/indexes.sql
        
        echo "Loading database functions..."
        PGPASSWORD=$DATABASE_PASSWORD psql -h "$DATABASE_HOST" -U "$DATABASE_USER" -d "$DATABASE_NAME" \
            -f /home/renderer/openstreetmap-carto/functions.sql
        
        touch /var/cache/renderd/.data_imported
        echo "Data import completed!"		
	fi
fi

# Start renderd in the background
echo "Starting renderd..."
sudo -u _renderd renderd -f -c /etc/renderd.conf &

# Start Apache in the background
echo "Starting Apache..."
apachectl stop 2>/dev/null || true
apachectl start

# Start Map Management API
echo "Starting Map Management API on port 5000..."
python3 /usr/local/bin/map_api.py &

# Keep container running by tailing Apache logs
tail -f /var/log/apache2/access.log /var/log/apache2/error.log
