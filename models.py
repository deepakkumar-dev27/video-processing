from factory import db  # Use the db instance from factory.py

class Video(db.Model):
    __tablename__ = "videos"

    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(255), nullable=False)
    storage_location = db.Column(db.String(50))  # S3, CloudflareR2, Server
    status = db.Column(db.String(50), default="Pending")  # Pending, Processing, Processed
    video_thumb= db.Column(db.String(500))
    thumbnail_url = db.Column(db.String(500))
    progress = db.Column(db.Integer, default=0)
    video_url = db.Column(db.String(500))
    uploaded_at = db.Column(db.DateTime, default=db.func.now())
    
class Client(db.Model):
    __tablename__ = "clients"
    
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.String(128), unique=True, nullable=False)
    hash_token = db.Column(db.String(256), unique=True, nullable=False)
    access_key = db.Column(db.String(256), nullable=True)
    secret_key = db.Column(db.String(256), nullable=True)
    bucket = db.Column(db.String(256), nullable=True)
    storage = db.Column(db.String(10), nullable=False)  # 's3' or 'r2'
    cloud_endpoint = db.Column(db.String(256), nullable=True)
    file_endpoint = db.Column(db.String(256), nullable=True)
    created_at = db.Column(db.DateTime, server_default=db.func.now())

class Admin(db.Model):
    __tablename__ = "admins"
    
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(128), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    created_at = db.Column(db.DateTime, server_default=db.func.now())
