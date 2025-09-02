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

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'admin_id' not in session:
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated_function

def register_routes(app):
    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        if request.method == "POST":
            username = request.form.get("username")
            password = request.form.get("password")
            
            admin = Admin.query.filter_by(username=username).first()
            if admin and check_password_hash(admin.password_hash, password):
                session['admin_id'] = admin.id
                return redirect(url_for('admin_clients'))
            
            return render_template("admin_login.html", error="Invalid credentials")
        
        return render_template("admin_login.html")
    
    @app.route("/admin/logout")
    def admin_logout():
        session.pop('admin_id', None)
        return redirect(url_for('admin_login'))
    
    @app.route("/admin/clients")
    @admin_required
    def admin_clients():
        clients = Client.query.all()
        return render_template("admin_clients.html", clients=clients)
    
    @app.route("/admin/client/<int:client_id>")
    @admin_required
    def admin_get_client(client_id):
        client = Client.query.get_or_404(client_id)
        return jsonify({
            'client_id': client.client_id,
            'hash_token': client.hash_token,
            'access_key': client.access_key,
            'secret_key': client.secret_key,
            'bucket': client.bucket,
            'storage': client.storage,
            'cloud_endpoint': client.cloud_endpoint,
            'file_endpoint': client.file_endpoint
        })
    
    @app.route("/admin/client/add", methods=["POST"])
    @admin_required
    def admin_add_client():
        try:
            data = request.get_json()
            if not data:
                return jsonify({"error": "Invalid JSON data"}), 400

            # Create new client
            raw_token = f"{data['access_key']}-{data['bucket']}"
            client = Client(
                client_id=str(uuid.uuid4()),
                storage=data.get('storage'),
                access_key=data.get('access_key'),
                secret_key=data.get('secret_key'),
                bucket=data.get('bucket'),
                cloud_endpoint=data.get('cloud_endpoint'),
                file_endpoint=data.get('file_endpoint'),
                hash_token = hashlib.sha256(raw_token.encode()).hexdigest()
            )
            
            db.session.add(client)
            db.session.commit()
            
            return jsonify({
                "success": True,
                "message": "Client added successfully",
                "client_id": client.client_id
            })
            
        except Exception as e:
            db.session.rollback()
            return jsonify({"error": str(e)}), 500

    @app.route("/admin/client/<client_id>", methods=["GET"])
    @admin_required
    def get_client(client_id):
        try:
            client = Client.query.filter_by(client_id=client_id).first()
            if not client:
                return jsonify({"error": "Client not found"}), 404
            
            return jsonify({
                "client_id": client.client_id,
                "hash_token": client.hash_token,
                "storage": client.storage,
                "access_key": client.access_key,
                "bucket": client.bucket,
                "cloud_endpoint": client.cloud_endpoint,
                "file_endpoint": client.file_endpoint
            })
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/admin/client/edit/<client_id>", methods=["POST"])
    @admin_required
    def edit_client(client_id):
        try:
            data = request.get_json()
            if not data:
                return jsonify({"error": "Invalid JSON data"}), 400

            client = Client.query.filter_by(client_id=client_id).first()
            if not client:
                return jsonify({"error": "Client not found"}), 404

            # Update client fields
            client.storage = data.get('storage', client.storage)
            client.access_key = data.get('access_key', client.access_key)
            if data.get('secret_key'):  # Only update if provided
                client.secret_key = data.get('secret_key')
            client.bucket = data.get('bucket', client.bucket)
            client.cloud_endpoint = data.get('cloud_endpoint', client.cloud_endpoint)
            client.file_endpoint = data.get('file_endpoint', client.file_endpoint)
            
            db.session.commit()
            return jsonify({
                "success": True,
                "message": "Client updated successfully"
            })
            
        except Exception as e:
            db.session.rollback()
            return jsonify({"error": str(e)}), 500

    @app.route("/admin/client/delete/<client_id>", methods=["POST"])
    @admin_required
    def delete_client(client_id):
        try:
            client = Client.query.filter_by(client_id=client_id).first()
            if not client:
                return jsonify({"success": False, "error": "Client not found"}), 404
            
            db.session.delete(client)
            db.session.commit()
            
            return jsonify({"success": True, "message": "Client deleted successfully"})
        except Exception as e:
            db.session.rollback()
            return jsonify({"success": False, "error": str(e)}), 500

    @app.route("/admin/profile", methods=['GET', 'POST'])
    @admin_required
    def admin_profile():
        admin = Admin.query.get(session['admin_id'])
        
        if request.method == 'POST':
            username = request.form.get('username')
            current_password = request.form.get('current_password')
            new_password = request.form.get('new_password')
            
            # Verify current password
            if not check_password_hash(admin.password_hash, current_password):
                return jsonify({
                    'success': False,
                    'message': 'Current password is incorrect'
                })
            
            # Update username if changed
            if username != admin.username:
                # Check if username is already taken
                if Admin.query.filter_by(username=username).first():
                    return jsonify({
                        'success': False,
                        'message': 'Username is already taken'
                    })
                admin.username = username
            
            # Update password if provided
            if new_password:
                admin.password_hash = generate_password_hash(new_password)
            
            try:
                db.session.commit()
                return jsonify({
                    'success': True,
                    'message': 'Profile updated successfully'
                })
            except Exception as e:
                db.session.rollback()
                return jsonify({
                    'success': False,
                    'message': f'Error updating profile: {str(e)}'
                })
        
        return render_template('admin_profile.html', admin=admin)

    @app.route("/admin/dashboard")
    @admin_required
    def admin_dashboard():
        # Get all clients
        clients = Client.query.all()
        
        # Get recent clients (last 5)
        recent_clients = Client.query.order_by(Client.id.desc()).limit(5).all()
        
        # Calculate storage distribution
        r2_count = Client.query.filter_by(storage='r2').count()
        s3_count = Client.query.filter_by(storage='s3').count()
        server_count = 0  # If you have server storage
        
        # Calculate total videos and processing videos
        total_videos = Video.query.count()
        processing_videos = Video.query.filter_by(status='Processing').count()
        
        # Calculate total storage used (you may want to implement your own logic)
        storage_used = "0 GB"  # Placeholder
        
        stats = {
            'total_clients': len(clients),
            'total_videos': total_videos,
            'processing_videos': processing_videos,
            'storage_used': storage_used,
            'r2_count': r2_count,
            's3_count': s3_count,
            'server_count': server_count
        }
        
        return render_template(
            "admin_dashboard.html",
            stats=stats,
            recent_clients=recent_clients
        )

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
    
    @app.route("/upload-files", methods=["POST"])
    @cross_origin()
    def upload_files_to_r2():
        """
        Upload multiple files to Cloudflare R2 and return their URLs.
        For video files, generate and upload a thumbnail.
        """
        # hash_token = request.form.get("hash_token")
        # if not hash_token:
        #     return jsonify({"error": "Missing hash token"}), 400
        # client = Client.query.filter_by(hash_token=hash_token).first()
        # if not client:
        #     return jsonify({"error": "Invalid or unknown hash token"}), 400
        
        # clientdetails = Client.query.filter_by(hash_token=hash_token).first() 


        
        aws_access_key = 'ab4b1cc738ff04312f3f42afccb4bf3c'
        aws_secret_key = '14a916cf29e2e79ed9b03b23ade5337cf1948d318dcbe68d9c85c843e9c8e94d'
        r2_bucket      = 'hycbase'
        r2_endpoint    = 'https://f31d22c2314a91e482725defaf8dbd92.r2.cloudflarestorage.com'
        public_base_url = 'https://r2.devsparxit.com'

        # aws_access_key = clientdetails.access_key
        # aws_secret_key = clientdetails.secret_key
        # r2_bucket = clientdetails.bucket
        # r2_endpoint = clientdetails.cloud_endpoint
        # public_base_url = clientdetails.file_endpoint


        MAX_FILE_COUNT = 10  # Limit to 5 files at a time
        MAX_FILE_SIZE_MB = 50  # Limit to 50 MB per file

        # Video file extensions to create thumbnails for
        VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mov', '.mkv', '.wmv', '.flv', '.webm','.webp'}

        # Ensure files are in the request
        if "files[]" not in request.files:
            return jsonify({"error": "No files provided"}), 400

        files = request.files.getlist("files[]")

        # Validate file count
        if len(files) > MAX_FILE_COUNT:
            return jsonify({"error": f"Too many files. Maximum {MAX_FILE_COUNT} files are allowed at a time."}), 400

        session = boto3.session.Session(
            aws_access_key_id=  aws_access_key,
            aws_secret_access_key=  aws_secret_key,
        )
        s3 = session.resource("s3", endpoint_url=r2_endpoint)

        uploaded_files = []
        try:
            for file in files:
                # Validate that the file is not empty
                if not file.filename:
                    continue  # Skip empty files

                # Validate file size
                file.seek(0, os.SEEK_END)  # Move the cursor to the end of the file
                file_size_mb = file.tell() / (1024 * 1024)  # Get file size in MB
                file.seek(0)  # Reset the file cursor to the start for uploading
                if file_size_mb > MAX_FILE_SIZE_MB:
                    return jsonify({"error": f"File '{file.filename}' exceeds the size limit of {MAX_FILE_SIZE_MB} MB."}), 400

                # Generate unique filename
                file_ext = os.path.splitext(file.filename)[1].lower()
                unique_filename = f"{uuid.uuid4().hex}{file_ext}"
                secure_file_name = secure_filename(unique_filename)

                # Upload file directly to R2
                file_key = secure_file_name
                s3.Bucket(r2_bucket).put_object(Key=file_key, Body=file)

                # Generate the URL for the uploaded file
                file_url = f"{public_base_url}/{file_key}"
                
                # Video thumbnail generation
                thumbnail_url = None
                if file_ext in VIDEO_EXTENSIONS:
                    try:
                        # Save the uploaded video file temporarily
                        temp_video_path = os.path.join(tempfile.gettempdir(), secure_file_name)         
                        file.seek(0)
                        file.save(temp_video_path)

                        # Generate thumbnail filename
                        thumbnail_filename = f"{uuid.uuid4().hex}_thumbnail.jpg"
                        secure_thumbnail_name = secure_filename(thumbnail_filename)
                        thumbnail_path = os.path.join(tempfile.gettempdir(), secure_thumbnail_name)

                        # Generate thumbnail using FFmpeg
                        # Capture thumbnail at 10% of video duration
                        ffmpeg_command = [
                            'ffmpeg', 
                            '-i', temp_video_path, 
                            '-vf', 'thumbnail,scale=640:-1', 
                            '-frames:v', '1', 
                            thumbnail_path
                        ]
                        
                        subprocess.run(ffmpeg_command, check=True)

                        # Upload thumbnail to R2
                        with open(thumbnail_path, 'rb') as thumbnail_file:
                            s3.Bucket(r2_bucket).put_object(
                                Key=secure_thumbnail_name, 
                                Body=thumbnail_file
                            )

                        # Generate thumbnail URL
                        thumbnail_url = f"{public_base_url}/{secure_thumbnail_name}"

                        # Clean up temporary files
                        os.remove(temp_video_path)
                        os.remove(thumbnail_path)

                    except subprocess.CalledProcessError:
                        # Log the error, but don't fail the entire upload
                        app.logger.error(f"Failed to generate thumbnail for {file.filename}")
                    except Exception as thumbnail_error:
                        app.logger.error(f"Thumbnail generation error: {str(thumbnail_error)}")

                # Prepare file upload response
                file_info = {
                    "filename": file.filename,
                    "file_url": file_url,
                }
                
                # Add thumbnail URL if generated
                if thumbnail_url:
                    file_info["thumbnail"] = thumbnail_url

                uploaded_files.append(file_info)

            if not uploaded_files:
                return jsonify({"error": "No valid files to upload"}), 400

            return jsonify({
                "message": "Files uploaded successfully",
                "uploaded_files": uploaded_files
            }), 200

        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/register-client", methods=["POST"])
    @cross_origin()
    def register_client():
        """
        API to register a client with storage credentials.
        """
        data = request.get_json()
        if not data:
            return jsonify({"error": "Invalid JSON body."}), 400

        required_fields = [
            "access_key", "secret_key",
            "bucket", "cloud_endpoint", "file_endpoint", "storage"
        ]

        # Check for missing fields
        missing_fields = [field for field in required_fields if field not in data]
        if missing_fields:
            return jsonify({"error": f"Missing fields: {', '.join(missing_fields)}"}), 400

        # Validate storage type
        if data['storage'] not in ['r2', 's3']:
            return jsonify({"error": "Storage must be either 'r2' or 's3'"}), 400

        # Generate unique client_id and hash_token
        client_id = str(uuid.uuid4())
        raw_token = f"{client_id}-{data['access_key']}-{data['bucket']}"
        hash_token = hashlib.sha256(raw_token.encode()).hexdigest()

        # Add client to the database
        new_client = Client(
            client_id=client_id,
            hash_token=hash_token,
            access_key=data["access_key"],
            secret_key=data["secret_key"],
            bucket=data["bucket"],
            storage=data["storage"],
            cloud_endpoint=data["cloud_endpoint"],
            file_endpoint=data["file_endpoint"]
        )
        db.session.add(new_client)
        db.session.commit()

        return jsonify({
            "message": "Client registered successfully.",
            "hash_token": hash_token,
            "client_id": client_id
        }), 201

    @app.route("/api/client/edit", methods=["PUT"])
    @cross_origin()
    def api_edit_client():
        """
        API to edit a client's storage credentials based on their hash token.
        """
        data = request.get_json()
        if not data:
            return jsonify({"error": "Invalid JSON body."}), 400

        # Check if hash_token is provided
        hash_token = data.get("hash_token")
        if not hash_token:
            return jsonify({"error": "hash_token is required to edit client details."}), 400

        # Fetch the client using the hash_token
        client = Client.query.filter_by(hash_token=hash_token).first()
        if not client:
            return jsonify({"error": "Client not found."}), 404

        # Validate storage type if provided
        if 'storage' in data and data['storage'] not in ['r2', 's3']:
            return jsonify({"error": "Storage must be either 'r2' or 's3'"}), 400

        # Allowed fields to update
        updatable_fields = [
            "access_key", "secret_key", "bucket",
            "cloud_endpoint", "file_endpoint", "storage"
        ]
        
        # Update the fields if they exist in the request
        for field in updatable_fields:
            if field in data:
                setattr(client, field, data[field])
        
        try:
            db.session.commit()
            return jsonify({"message": "Client updated successfully."}), 200
        except Exception as e:
            db.session.rollback()
            return jsonify({"error": f"Failed to update client: {str(e)}"}), 500

    @app.route("/upload-multiple-files", methods=["POST"])
    @cross_origin()
    def upload_multiple_files_to_r2():
        """
        Upload multiple files to Cloudflare R2 and track progress using SSE.
        """
        hash_token = request.form.get("hash_token")
        if not hash_token:
            return jsonify({"error": "Missing hash token"}), 400
        client = Client.query.filter_by(hash_token=hash_token).first()
        if not client:
            return jsonify({"error": "Invalid or unknown hash token"}), 400
        
        clientdetails = Client.query.filter_by(hash_token=hash_token).first() 

        # Retrieve AWS credentials and R2 settings from app config
        # access_key = app.config["access_key"]
        # secret_key = app.config["secret_key"]
        # r2_bucket = app.config["bucket"]
        # r2_endpoint = app.config["cloud_endpoint"]

        access_key = clientdetails.access_key
        secret_key = clientdetails.secret_key
        r2_bucket = clientdetails.bucket
        r2_endpoint = clientdetails.cloud_endpoint
        public_base_url = clientdetails.file_endpoint

        # File validation parameters
        VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mov', '.mkv', '.wmv', '.flv', '.webm'}
        MAX_FILE_COUNT = 10  # Maximum number of files allowed

        # Validate file presence in the request
        if "files[]" not in request.files:
            return jsonify({"error": "No files provided"}), 400

        # Get list of files from request
        files = request.files.getlist("files[]")

        if len(files) > MAX_FILE_COUNT:
            return jsonify({"error": f"Too many files. Maximum {MAX_FILE_COUNT} files allowed."}), 400

        # Generate a unique task ID
        task_id = str(uuid.uuid4())

        # Prepare file data and process video files
        file_data = []
        file_responses = []  # To store file details to return
        for file in files:
            filename = secure_filename(file.filename)
            extension = os.path.splitext(filename)[1].lower()

            if extension in VIDEO_EXTENSIONS:
                response = process_video(file, '', 'CloudflareR2',hash_token)  # Video processing
                
            file.seek(0)  # Reset file pointer
            content = BytesIO(file.read())
            file_data.append({
                "filename": filename,
                "video_url": response.get('video_url') if response else None,
                "content": content,
                "content_type": file.content_type,
                "size": len(content.getvalue())
            })

        try:
            session = boto3.session.Session(
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key
            )
            s3 = session.resource("s3", endpoint_url=r2_endpoint)

            # total_size = sum(f["size"] for f in file_data)
            # uploaded_size = 0

            for file_info in file_data:
                unique_filename = f"{uuid.uuid4().hex[:10]}_{file_info['filename']}"
                s3.Bucket(r2_bucket).put_object(
                    Key=unique_filename, 
                    Body=file_info["content"], 
                    ContentType=file_info["content_type"]
                )

                # Generate thumbnail only for video files
                thumbnail_url = None
                if os.path.splitext(file_info["filename"])[1].lower() in VIDEO_EXTENSIONS:
                    thumbnail_url = generate_thumbnail(file_info, s3, r2_bucket, unique_filename ,public_base_url)

                
                # uploaded_size += file_info["size"]

                file_responses.append({
                    "filename": file_info["filename"],
                    "file_url": file_info['video_url'] if os.path.splitext(file_info["filename"])[1].lower() in VIDEO_EXTENSIONS else public_base_url + "/" + unique_filename,
                    "thumbnail_url": thumbnail_url
                })

            return jsonify({
                "task_id": task_id,
                "video_id": response.get('video_id') if response else None,
                "files": file_responses
            }), 202

        except Exception as e:
            app.logger.error(f"Upload error: {str(e)}")
            return jsonify({"error": str(e)}), 500

    def generate_thumbnail(file_info, s3, bucket, unique_filename ,public_base_url):
        """Generate and upload a thumbnail for video files."""
        try:
            VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mov', '.mkv', '.wmv', '.flv', '.webm'}
            extension = os.path.splitext(file_info["filename"])[1].lower()
            if extension not in VIDEO_EXTENSIONS:
                return None
            
            temp_video_path = os.path.join(tempfile.gettempdir(), unique_filename)
            with open(temp_video_path, "wb") as temp_video_file:
                temp_video_file.write(file_info["content"].getvalue())

            thumbnail_filename = f"{uuid.uuid4().hex}_thumbnail.jpg"
            thumbnail_path = os.path.join(tempfile.gettempdir(), thumbnail_filename)

            subprocess.run([
                "ffmpeg",
                "-i", temp_video_path,
                "-vf", "thumbnail,scale=640:-1",
                "-frames:v", "1",
                thumbnail_path
            ], check=True)

            with open(thumbnail_path, "rb") as thumbnail_file:
                s3.Bucket(bucket).put_object(
                    Key=thumbnail_filename,
                    Body=thumbnail_file,
                    ContentType="image/jpeg"
                )

            os.remove(temp_video_path)
            os.remove(thumbnail_path)
            return f"{public_base_url}/{thumbnail_filename}"
            
        except Exception as e:
            app.logger.error(f"Thumbnail generation error: {str(e)}")
            return None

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
        if not file or not file.filename.lower().endswith(('.mp4', '.mkv', '.webm', '.avi', '.mov','HEVC')):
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
