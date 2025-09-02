from models import db, Video, Client, Admin
from celery import current_app as current_celery
import os
import uuid
import boto3
import hashlib
from werkzeug.utils import secure_filename
import tempfile
import subprocess
from flask import Flask, request, jsonify, stream_with_context, Response, render_template, redirect, url_for, session
from flask_cors import CORS, cross_origin
import time
import json
from io import BytesIO
from functools import wraps
from werkzeug.security import generate_password_hash, check_password_hash

progress_tracker = {}

app = Flask(__name__)
CORS(app, resources={r"/*": {"origins": "*"}})
app.secret_key = os.urandom(24)  # Add this line for session management

def register_routes(app):
    @app.route("/upload", methods=["POST"])
    @cross_origin()
    def upload_video():
        """
        Handle video uploads and initiate processing.
        """
        # Validate presence of required fields
        if "file" not in request.files:
            return jsonify({"error": "No file provided"}), 400
        if "storage_option" not in request.form:
            return jsonify({"error": "No storage option provided"}), 400
        if "hash_token" not in request.form:
            return jsonify({"error": "No hash token provided"}), 400

        # Check if hash_token exists in the client table
        hash_token = request.form["hash_token"]
        client = Client.query.filter_by(hash_token=hash_token).first()
        if not client:
            return jsonify({"error": "Invalid or unknown hash token"}), 400

        # Get file and metadata from request
        file = request.files["file"]
        thumbnail = request.files.get("video_thumb")
        storage_option = request.form["storage_option"]
        hash_token = request.form["hash_token"]

        # Process the video and get the response
        response = process_video(file, thumbnail, storage_option, hash_token)

        # Return a JSON response with video information
        return jsonify({
            "message": response['message'],
            "video_id": response['video_id'],
            "video_url": response['video_url'],
            "thumbnail_url": response['thumbnail_url'],
            "original_video_url": response['original_video_url']
        }), 200

    @app.route("/status/<int:video_id>", methods=["GET"])
    @cross_origin()
    def check_status(video_id):
        video = Video.query.get(video_id)
        if not video:
            return jsonify({"error": "Video not found"}), 404

        return jsonify({
            "video_id": video.id,
            "filename": video.filename,
            "video_thumb": video.video_thumb,
            "status": video.status,
            "storage_location": video.storage_location,
            "video_url": video.video_url,
            "video_thumb_url": video.thumbnail_url,
            "uploaded_at": video.uploaded_at.strftime('%Y-%m-%d %H:%M:%S') if video.uploaded_at else None
        })
        
    @app.route("/video/<int:video_id>", methods=["GET"])
    @cross_origin()
    def get_video_url(video_id):
        """Generate and return the public URL of the video."""
        video = Video.query.get(video_id)
        if not video:
            return jsonify({"error": "Video not found"}), 404
        
        if video.storage_location == "CloudflareR2":
            # Append the Cloudflare R2 base URL to the video path
            public_url = f"https://r2.devsparxit.com/{video.video_url}"
            thumbnail_url = f"https://r2.devsparxit.com/{video.thumbnail_url}"
        else:
            public_url = video.video_url

        return jsonify({
            "video_id": video.id,
            "video_url": public_url,
            "thumbnail_url": thumbnail_url
        })
    

    @app.route("/upload-progress/<task_id>", methods=["GET"])
    @cross_origin()
    def upload_progress(task_id):
        """
        Track the upload progress and send updates using SSE.
        """
        # Check if video exists in the database
        video = Video.query.get(task_id)
        if video is None:
            # Define progress generator for in-memory tracking
            def generate_progress(task_id):
                while progress_tracker.get(task_id, {}).get("progress", 100) < 100:
                    progress_data = progress_tracker.get(task_id, {"progress": 0, "uploaded_files": [], "uploaded_bytes": 0, "total_bytes": 1})
                    
                    # Send progress updates as SSE data
                    yield f"data: {json.dumps(progress_data)}\n\n"
                    time.sleep(0.5)

                # Send final update and complete status
                final_data = progress_tracker.pop(task_id, None)
                if final_data:
                    final_data["complete"] = True
                    yield f"data: {json.dumps(final_data)}\n\n"
        else:
            print("Video found in the database")
            # Define progress generator for database tracking
            def generate_progress(task_id):
                while video.progress < 100:
                    db.session.refresh(video)
                    yield f"data: {json.dumps({'progress': video.progress})}\n\n"
                    time.sleep(0.5)

                video_url = "https://r2.devsparxit.com/" + video.video_url
                yield f"data: {json.dumps({'progress': 100, 'complete': True})}\n\n"

        # Return the progress stream
        return Response(stream_with_context(generate_progress(task_id)), content_type="text/event-stream")

    def process_video(file ,thumbnail, storage_option, hash_token):
        """
        Handle video uploads and save to the database.
        This function is called when a video is uploaded to the server.
        It checks if the file is a valid video file, saves it to the database,
        and then calls the process_video task to process the video.
        """
        print("Processing video...")
        
        # Check if the file is a valid video file
        if not file or not file.filename.lower().endswith(('.mp4', '.mkv', '.webm', '.avi', '.mov')):
            return jsonify({"error": "Invalid file type. Only video files are accepted"}), 400
        
        # Check if the storage option is valid
        if storage_option not in ["s3", "CloudflareR2", "Server"]:
            return jsonify({"error": "Invalid storage option"}), 400
        clientdetails = Client.query.filter_by(hash_token=hash_token).first()
        print(clientdetails)

        if not clientdetails:
            raise ValueError("Invalid hash token. Client details not found.")

        # Fetch credentials and configuration based on the storage type
        if storage_option.lower() == "cloudflarer2":
            public_base_url = clientdetails.file_endpoint
        elif storage_option.lower() == "s3":
            public_base_url = clientdetails.file_endpoint
        else:
            raise ValueError("Invalid storage type. Must be 'Cloudflare_r2' or 's3'.")
        
        # Create a temporary file for the video
        with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(file.filename)[1]) as temp_video:
            temp_video.write(file.read())  # Save the uploaded video to the temp file
            temp_video_path = temp_video.name  # Get the temp file path

        unique_filename = os.path.splitext(os.path.basename(temp_video_path))[0]
        # If a thumbnail is provided, save it to the upload directory
        if thumbnail:
            unique_thumb_name = f"{uuid.uuid4().hex[:10]}"
            thumbnail_path = upload_file_to_storage(thumbnail, unique_filename, "image", hash_token,storage_option)
        else:
            # Generate thumbnail if not provided
            unique_thumb_name = f"{uuid.uuid4().hex[:10]}"
            temp_thumbnail_path = os.path.join(tempfile.gettempdir(), f"{unique_thumb_name}.jpg")
            
            # Generate thumbnail using FFmpeg
            ffmpeg_command = [
                'ffmpeg',
                '-i', temp_video_path,
                '-vf', 'thumbnail,scale=640:-1',
                '-frames:v', '1',
                temp_thumbnail_path
            ]
            
            try:
                subprocess.run(ffmpeg_command, check=True)
                with open(temp_thumbnail_path, 'rb') as temp_thumbnail_file:
                    thumbnail_path = upload_file_to_storage(temp_thumbnail_file, unique_filename, "image", hash_token,storage_option)
                os.remove(temp_thumbnail_path)
            except subprocess.CalledProcessError:
                app.logger.error(f"Failed to generate thumbnail for {file.filename}")
                unique_thumb_name = None
                thumbnail_path = None
        
        # Generate a URL for the thumbnail
        thumbnail_url = thumbnail_path if thumbnail_path else None

        # Create a new Video object and add it to the database
        video = Video(
            filename=unique_filename,
            storage_location=storage_option,
            video_thumb=unique_thumb_name
        )
        db.session.add(video)
        db.session.commit()
        
        # Return a response with the video ID and the URL of the processed video
        filename = os.path.splitext(video.filename)[0]
        # file_path = upload_file_to_r2(file,unique_filename,"video")
        file_path = None
        # Call the process_video task to process the video
        process_video_task = current_celery.tasks["tasks.process_video"]
        process_video_task.delay(video.id, storage_option, temp_video_path,hash_token)
        
        return {
            "message": "Video uploaded successfully",
            "video_id": video.id,
            "video_url": f"{public_base_url}/{filename}/playlist.m3u8",
            "thumbnail_url": thumbnail_url,
            "original_video_url": f"{public_base_url}/{file_path}",
        }

    def upload_file_to_storage(file, folder_name, file_type, hash_token, storage):
        """
        Upload a file (image or video) to Cloudflare R2 or AWS S3 storage.

        Args:
            file: The file object or file-like object (e.g., BytesIO) to be uploaded.
            folder_name: The folder name or path where the file should be uploaded.
            file_type: The type of file being uploaded ("image" or "video").
            hash_token: The client hash token to fetch credentials from the database.
            storage: The storage type ("Cloudflare_r2" or "s3").

        Returns:
            The accessible URL of the uploaded file in the selected storage if successful, otherwise None.
        """
        clientdetails = Client.query.filter_by(hash_token=hash_token).first()

        if not clientdetails:
            raise ValueError("Invalid hash token. Client details not found.")

        # Fetch credentials and configuration based on the storage type
        if storage.lower() == "cloudflarer2":
            access_key = clientdetails.access_key
            secret_key = clientdetails.secret_key
            bucket_name = clientdetails.bucket
            endpoint_url = clientdetails.cloud_endpoint
            public_base_url = clientdetails.file_endpoint  # Ensure this field exists in the client details
        elif storage.lower() == "s3":
            access_key = clientdetails.access_key
            secret_key = clientdetails.secret_key
            bucket_name = clientdetails.bucket
            endpoint_url = clientdetails.cloud_endpoint
            public_base_url = clientdetails.file_endpoint
        else:
            raise ValueError("Invalid storage type. Must be 'Cloudflare_r2' or 's3'.")

        # Create a boto3 session
        session = boto3.session.Session(
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
        )

        s3 = session.resource("s3", endpoint_url=endpoint_url)

        # Set content type based on file type
        if file_type == "image":
            content_type = "image/jpeg"
            file_extension = ".jpg"
        elif file_type == "video":
            content_type = "video/mp4"
            file_extension = ".mp4"
        else:
            raise ValueError("Invalid file type. Must be 'image' or 'video'.")

        # Generate the object key (path) in the bucket
        file_key = f"{folder_name}/{os.path.basename(folder_name)}{file_extension}"

        try:
            # Ensure the file pointer is at the beginning
            if hasattr(file, 'seek'):
                file.seek(0)

            # Upload the file to the selected bucket
            s3.Bucket(bucket_name).put_object(Key=file_key, Body=file, ContentType=content_type)
            print(f"{file_type.capitalize()} uploaded successfully to {file_key} in {storage}")

            # Return the public URL of the uploaded file
            public_url = f"{public_base_url}/{file_key}"
            return public_url
        except Exception as e:
            print(f"Error uploading {file_type} to {storage}: {e}")
            return None
