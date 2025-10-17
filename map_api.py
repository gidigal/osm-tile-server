#!/usr/bin/env python3
"""
Map Management API for OSM Tile Server
Provides endpoints to switch between maps and get boundary information
"""

from flask import Flask, jsonify, request
import json
import os
import subprocess
import psycopg2
from pathlib import Path

app = Flask(__name__)

# Configuration
DATA_DIR = '/data'
CONFIG_FILE = os.path.join(DATA_DIR, 'current_map.json')
DB_CONFIG = {
    'host': os.getenv('DATABASE_HOST', 'postgres'),
    'database': os.getenv('DATABASE_NAME', 'gis'),
    'user': os.getenv('DATABASE_USER', 'renderer'),
    'password': os.getenv('DATABASE_PASSWORD', 'renderer_password')
}

# Map configurations with their bounding boxes
MAP_CONFIGS = {
    'rechovot': {
        'filename': 'rechovot.osm.pbf',
        'bounds': {
            'min_lon': 34.7044487,
            'min_lat': 31.7542269,
            'max_lon': 35.1227361,
            'max_lat': 31.9545361
        }
    },
    'mevaseret-tsion': {
        'filename': 'mevaseret-tsion.osm.pbf',
        'bounds': {
            'min_lon': 35.047395,
            'min_lat': 31.7597083,
            'max_lon': 35.2020907,
            'max_lat': 31.8328284
        }
    }
}


def get_current_map():
    """Load current map configuration from file"""
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, 'r') as f:
            return json.load(f)
    return {'map': None, 'filename': None}


def set_current_map(map_name, filename):
    """Save current map configuration to file"""
    config = {
        'map': map_name,
        'filename': filename,
        'bounds': MAP_CONFIGS[map_name]['bounds']
    }
    with open(CONFIG_FILE, 'w') as f:
        json.dump(config, f, indent=2)
    return config


def drop_osm_tables():
    """Drop OSM tables from database"""
    conn = psycopg2.connect(**DB_CONFIG)
    cur = conn.cursor()
    
    tables = [
        'planet_osm_point',
        'planet_osm_line',
        'planet_osm_polygon',
        'planet_osm_roads',
        'planet_osm_nodes',
        'planet_osm_ways',
        'planet_osm_rels',
        'osm2pgsql_properties'
    ]
    
    for table in tables:
        cur.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    
    conn.commit()
    cur.close()
    conn.close()


def import_osm_data(filename):
    """Import OSM data using osm2pgsql"""
    osm_file = os.path.join(DATA_DIR, filename)
    
    if not os.path.exists(osm_file):
        raise FileNotFoundError(f"OSM file not found: {osm_file}")
    
    cmd = [
        'osm2pgsql',
        '-d', DB_CONFIG['database'],
        '-H', DB_CONFIG['host'],
        '-U', DB_CONFIG['user'],
        '--create', '--slim', '-G', '--hstore',
        '--tag-transform-script', '/home/renderer/openstreetmap-carto/openstreetmap-carto.lua',
        '-C', '2500',
        '--number-processes', '1',
        '-S', '/home/renderer/openstreetmap-carto/openstreetmap-carto.style',
        osm_file
    ]
    
    env = os.environ.copy()
    env['PGPASSWORD'] = DB_CONFIG['password']
    
    result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    
    if result.returncode != 0:
        raise Exception(f"osm2pgsql failed: {result.stderr}")
    
    return result.stdout


def create_indexes():
    """Create required indexes"""
    conn = psycopg2.connect(**DB_CONFIG)
    cur = conn.cursor()
    
    with open('/home/renderer/openstreetmap-carto/indexes.sql', 'r') as f:
        cur.execute(f.read())
    
    conn.commit()
    cur.close()
    conn.close()


def load_functions():
    """Load database functions"""
    conn = psycopg2.connect(**DB_CONFIG)
    cur = conn.cursor()
    
    with open('/home/renderer/openstreetmap-carto/functions.sql', 'r') as f:
        cur.execute(f.read())
    
    conn.commit()
    cur.close()
    conn.close()


def clear_tile_cache():
    """Clear the tile cache"""
    cache_dir = '/var/cache/renderd/tiles'
    if os.path.exists(cache_dir):
        subprocess.run([f'rm -rf {cache_dir}/*'], shell=True)
        #subprocess.run(['sudo rm -rf /var/cache/renderd/tiles/*'], shell=True)
        #subprocess.run(['rm', '-rf', f'{cache_dir}/*'], shell=True)



def restart_renderd():
    """Restart renderd service"""
    # Kill existing renderd processes
    subprocess.run(['pkill', '-9', 'renderd'], stderr=subprocess.DEVNULL)
    
    # Start renderd in background
    subprocess.Popen(
        ['renderd', '-f', '-c', '/etc/renderd.conf'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL
    )


@app.route('/api/map/current', methods=['GET'])
def get_current_map_info():
    """Get information about currently loaded map"""
    current = get_current_map()
    
    if current['map'] is None:
        return jsonify({
            'error': 'No map currently loaded',
            'available_maps': list(MAP_CONFIGS.keys())
        }), 404
    
    return jsonify({
        'map': current['map'],
        'filename': current['filename'],
        'bounds': current['bounds']
    })


@app.route('/api/map/bounds', methods=['GET'])
def get_map_bounds():
    """Get GPS boundaries of current map"""
    current = get_current_map()
    
    if current['map'] is None:
        return jsonify({'error': 'No map currently loaded'}), 404
    
    bounds = current['bounds']
    
    return jsonify({
        'map': current['map'],
        'bounds': {
            'min_longitude': bounds['min_lon'],
            'min_latitude': bounds['min_lat'],
            'max_longitude': bounds['max_lon'],
            'max_latitude': bounds['max_lat']
        },
        'center': {
            'longitude': (bounds['min_lon'] + bounds['max_lon']) / 2,
            'latitude': (bounds['min_lat'] + bounds['max_lat']) / 2
        }
    })


@app.route('/api/map/check-location', methods=['POST'])
def check_location():
    """Check if a GPS location is within current map boundaries"""
    data = request.get_json()
    
    if not data or 'latitude' not in data or 'longitude' not in data:
        return jsonify({'error': 'Missing latitude or longitude'}), 400
    
    lat = float(data['latitude'])
    lon = float(data['longitude'])
    
    current = get_current_map()
    
    if current['map'] is None:
        return jsonify({'error': 'No map currently loaded'}), 404
    
    bounds = current['bounds']
    
    is_within = (
        bounds['min_lon'] <= lon <= bounds['max_lon'] and
        bounds['min_lat'] <= lat <= bounds['max_lat']
    )
    
    return jsonify({
        'map': current['map'],
        'location': {'latitude': lat, 'longitude': lon},
        'is_within_bounds': is_within,
        'bounds': bounds
    })


@app.route('/api/map/switch', methods=['POST'])
def switch_map():
    """Switch to a different map"""
    data = request.get_json()
    
    if not data or 'map' not in data:
        return jsonify({
            'error': 'Missing map parameter',
            'available_maps': list(MAP_CONFIGS.keys())
        }), 400
    
    requested_map = data['map']
    
    if requested_map not in MAP_CONFIGS:
        return jsonify({
            'error': f'Invalid map: {requested_map}',
            'available_maps': list(MAP_CONFIGS.keys())
        }), 400
    
    # Check current map
    current = get_current_map()
    
    if current['map'] == requested_map:
        return jsonify({
            'message': f'Map {requested_map} is already loaded',
            'map': requested_map,
            'bounds': MAP_CONFIGS[requested_map]['bounds']
        })
    
    # Check if OSM file exists
    osm_file = os.path.join(DATA_DIR, MAP_CONFIGS[requested_map]['filename'])
    if not os.path.exists(osm_file):
        return jsonify({
            'error': f'OSM file not found: {MAP_CONFIGS[requested_map]["filename"]}',
            'expected_path': osm_file
        }), 404
    
    try:
        # Switch map
        app.logger.info(f'Switching from {current["map"]} to {requested_map}')
        
        # 1. Drop existing OSM tables
        app.logger.info('Dropping OSM tables...')
        drop_osm_tables()
        
        # 2. Import new OSM data
        app.logger.info(f'Importing {MAP_CONFIGS[requested_map]["filename"]}...')
        import_osm_data(MAP_CONFIGS[requested_map]['filename'])
        
        # 3. Create indexes
        app.logger.info('Creating indexes...')
        create_indexes()
        
        # 4. Load functions
        app.logger.info('Loading functions...')
        load_functions()
        
        # 5. Clear tile cache
        app.logger.info('Clearing tile cache...')
        clear_tile_cache()
        
        # 6. Update current map config
        config = set_current_map(requested_map, MAP_CONFIGS[requested_map]['filename'])
        
        # 7. Restart renderd
        app.logger.info('Restarting renderd...')
        restart_renderd()
        
        return jsonify({
            'message': f'Successfully switched to {requested_map}',
            'map': requested_map,
            'filename': MAP_CONFIGS[requested_map]['filename'],
            'bounds': MAP_CONFIGS[requested_map]['bounds']
        })
        
    except Exception as e:
        app.logger.error(f'Error switching map: {str(e)}')
        return jsonify({
            'error': f'Failed to switch map: {str(e)}'
        }), 500


@app.route('/api/maps', methods=['GET'])
def list_maps():
    """List all available maps"""
    available_maps = {}
    
    for map_name, config in MAP_CONFIGS.items():
        osm_file = os.path.join(DATA_DIR, config['filename'])
        available_maps[map_name] = {
            'filename': config['filename'],
            'exists': os.path.exists(osm_file),
            'bounds': config['bounds']
        }
    
    current = get_current_map()
    
    return jsonify({
        'current_map': current.get('map'),
        'available_maps': available_maps
    })


@app.route('/health', methods=['GET'])
def health():
    """Health check endpoint"""
    return jsonify({'status': 'ok'})


if __name__ == '__main__':
    # Ensure config file exists
    if not os.path.exists(CONFIG_FILE):
        set_current_map('rechovot', 'rechovot.osm.pbf')
    
    app.run(host='0.0.0.0', port=5000, debug=True)
