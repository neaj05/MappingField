
import os
from flask import Flask, send_file, request, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, current_user, login_required
from flask_bcrypt import Bcrypt
from dotenv import load_dotenv
from shapely.geometry import Polygon
from shapely.ops import transform as shapely_transform
from pyproj import Transformer

# --- App Configuration ---
load_dotenv() # Load environment variables from .env

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY")
project_dir = os.path.dirname(os.path.abspath(__file__))
database_file = "sqlite:///{}" .format(os.path.join(project_dir, "parcelles.db"))
app.config["SQLALCHEMY_DATABASE_URI"] = database_file
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)
bcrypt = Bcrypt(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login' # Redirect to login page if user is not logged in

# --- Database Models ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(120), nullable=False)
    parcels = db.relationship('Parcel', backref='owner', lazy=True)

class Parcel(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    area = db.Column(db.Float, default=0.0)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    points = db.relationship('GPSPoint', backref='parcel', lazy=True, cascade="all, delete-orphan")

class GPSPoint(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    latitude = db.Column(db.Float, nullable=False)
    longitude = db.Column(db.Float, nullable=False)
    timestamp = db.Column(db.DateTime, server_default=db.func.now())
    parcel_id = db.Column(db.Integer, db.ForeignKey('parcel.id'), nullable=False)

# This needs to be called after the models are defined and before the app runs.
with app.app_context():
    db.create_all()

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# --- Area Calculation ---
def calculate_area(points):
    if len(points) < 3:
        return 0.0

    # The points can be a list of dictionaries or a list of GPSPoint objects
    if isinstance(points[0], dict):
        polygon = Polygon([(p['lon'], p['lat']) for p in points])
    else:
        polygon = Polygon([(p.longitude, p.latitude) for p in points])

    transformer = Transformer.from_crs("EPSG:4326", "epsg:6933", always_xy=True)
    projected_polygon = shapely_transform(transformer.transform, polygon)
    return projected_polygon.area

# --- Web Routes ---
@app.route("/")
def index():
    return send_file('src/index.html')

# --- Auth API Routes ---
@app.route("/api/register", methods=['POST'])
def register():
    data = request.get_json()
    if not data or not data.get('username') or not data.get('password'):
        return jsonify({'error': 'Username and password required'}), 400
    
    hashed_password = bcrypt.generate_password_hash(data['password']).decode('utf-8')
    new_user = User(username=data['username'], password=hashed_password)
    db.session.add(new_user)
    db.session.commit()
    return jsonify({'message': 'User registered successfully'}), 201

@app.route("/api/login", methods=['POST'])
def login():
    data = request.get_json()
    user = User.query.filter_by(username=data.get('username')).first()
    if user and bcrypt.check_password_hash(user.password, data.get('password')):
        login_user(user)
        return jsonify({'message': 'Logged in successfully'})
    return jsonify({'error': 'Invalid credentials'}), 401

@app.route("/api/logout")
@login_required
def logout():
    logout_user()
    return jsonify({'message': 'Logged out successfully'})

@app.route("/api/user")
@login_required
def user_profile():
    return jsonify({'username': current_user.username})

# --- Protected Parcel API Routes ---
@app.route("/api/parcels", methods=['POST'])
@login_required
def create_parcel():
    data = request.get_json()
    if not data or 'name' not in data:
        return jsonify({'error': 'Le nom de la parcelle est requis'}), 400
    
    new_parcel = Parcel(name=data['name'], owner=current_user)
    db.session.add(new_parcel)
    db.session.commit()
    
    return jsonify({'id': new_parcel.id, 'name': new_parcel.name, 'area': new_parcel.area}), 201

@app.route("/api/parcels", methods=['GET'])
@login_required
def get_parcels():
    parcels = Parcel.query.filter_by(user_id=current_user.id).all()
    parcels_data = [{'id': p.id, 'name': p.name, 'area': p.area} for p in parcels]
    return jsonify(parcels_data)

@app.route("/api/parcels/<int:parcel_id>/points", methods=['POST'])
@login_required
def add_points_to_parcel(parcel_id):
    parcel = Parcel.query.get_or_404(parcel_id)
    if parcel.user_id != current_user.id:
        return jsonify({'error': 'Unauthorized'}), 403
        
    data = request.get_json()
    points_data = data.get('points')
    if not points_data or not isinstance(points_data, list):
        return jsonify({'error': 'Une liste de points est requise'}), 400

    # Add the new points to the existing ones
    for point_data in points_data:
        new_point = GPSPoint(
            latitude=point_data['lat'], 
            longitude=point_data['lon'], 
            parcel_id=parcel.id
        )
        db.session.add(new_point)
    
    # Recalculate area with all points
    all_points = parcel.points # This includes the newly added but not-yet-committed points
    parcel.area = calculate_area(all_points)
    
    db.session.commit()
    
    return jsonify({'message': f'{len(points_data)} points ajoutés.', 'new_area': parcel.area}), 201

@app.route("/api/parcels/<int:parcel_id>", methods=['GET', 'PUT', 'DELETE'])
@login_required
def parcel_detail_crud(parcel_id):
    parcel = Parcel.query.get_or_404(parcel_id)
    if parcel.user_id != current_user.id:
        return jsonify({'error': 'Unauthorized'}), 403

    if request.method == 'GET':
        points = [{'lat': pt.latitude, 'lon': pt.longitude} for pt in parcel.points]
        return jsonify({'id': parcel.id, 'name': parcel.name, 'area': parcel.area, 'points': points})

    if request.method == 'PUT':
        data = request.get_json()
        new_name = data.get('name')
        if not new_name or not new_name.strip():
            return jsonify({'error': 'Le nom ne peut pas être vide'}), 400
        parcel.name = new_name.strip()
        db.session.commit()
        return jsonify({'message': 'Parcelle mise à jour avec succès'})

    if request.method == 'DELETE':
        db.session.delete(parcel)
        db.session.commit()
        return jsonify({'message': 'Parcelle supprimée avec succès'})

