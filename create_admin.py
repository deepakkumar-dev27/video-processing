from factory import create_app, db
from models import Admin
from werkzeug.security import generate_password_hash
import sys

def create_admin_user(username, password):
    app, _ = create_app()
    
    with app.app_context():
        Admin.query.delete()
        db.session.commit()
        # Check if admin already exists
        existing_admin = Admin.query.filter_by(username=username).first()
        if existing_admin:
            print(f"Admin user '{username}' already exists.")
            return
        
        # Create new admin user
        admin = Admin(
            username=username,
            password_hash=generate_password_hash(password)
        )
        
        try:
            db.session.add(admin)
            db.session.commit()
            print(f"Admin user '{username}' created successfully!")
        except Exception as e:
            db.session.rollback()
            print(f"Error creating admin user: {e}")

if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python create_admin.py <username> <password>")
        sys.exit(1)
    
    username = 'admin'
    password = 'admin'
    create_admin_user(username, password)
