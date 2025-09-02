import os
class Config:
    # Flask configuration
    SECRET_KEY = "your-super-secret-key-here-12345"  # Change this to a secure random key in production
    
    # Database configuration
    SQLALCHEMY_DATABASE_URI = "sqlite:///videos_db.sqlite3"
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Celery configuration
    CELERY_BROKER_URL = "pyamqp://guest@localhost//"
    CELERY_RESULT_BACKEND = "rpc://"

    # AWS S3 Configuration
    access_key = "ab4b1cc738ff04312f3f42afccb4bf3c"
    secret_key = "14a916cf29e2e79ed9b03b23ade5337cf1948d318dcbe68d9c85c843e9c8e94d"
    S3_BUCKET = "hycbase"

    # Cloudflare R2 Configuration
    bucket = "hycbase"
    cloud_endpoint = "https://f31d22c2314a91e482725defaf8dbd92.r2.cloudflarestorage.com"
    public_base_url = "https://r2.devsparxit.com"
