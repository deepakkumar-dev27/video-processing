from factory import create_app

# Unpack the Flask app and Celery instance
app, celery = create_app()

if __name__ == "__main__":
     app.run(host="0.0.0.0", port=5000, debug=True)
