#!/bin/bash

# Activate the virtual environment
source myenv/bin/activate

# Run the Python app in the background
nohup python app.py > app.log 2>&1 &

# Run the Celery worker in the background
nohup celery -A tasks.celery worker --loglevel=info > celery.log 2>&1 &
