from factory import db, create_app
from models import Video, Client
from celery import Celery
import subprocess
import os
import boto3
import time
import uuid
# from werkzeug.utils import secure_filename
# from utils import generate_signed_url 
from concurrent.futures import ThreadPoolExecutor, as_completed

app, celery = create_app()

@celery.task(bind=True)
def process_video(self, video_id, storage_option, input_file ,hash_token,thumbnail_path = None,thumb_folder = None):
    """
    Process video using a shell script and upload to the specified storage.

    This function is called by Celery as a task, and it does the following:
    1. Retrieves the video object from the database
    2. Updates the status of the video to "Processing"
    3. Runs the shell script to process the video (using FFmpeg)
    4. Deletes the video from local storage
    5. Updates the status of the video to "Processed" and sets the video_url
       based on the storage option
    6. If a thumbnail is provided, uploads it to Cloudflare R2
    """
    with app.app_context():
        video = Video.query.get(video_id)
        if not video:
            print(f"Video with ID {video_id} not found.")
            return

        # Load configuration

        clientdetails = Client.query.filter_by(hash_token=hash_token).first() 


        # access_key = app.config["access_key"]
        # secret_key = app.config["secret_key"]
        # s3_bucket = app.config["S3_BUCKET"]
        # r2_bucket = app.config["bucket"]
        # r2_endpoint = app.config["cloud_endpoint"]

        access_key = clientdetails.access_key
        secret_key = clientdetails.secret_key
        r2_bucket = clientdetails.bucket
        s3_bucket = clientdetails.bucket
        r2_endpoint = clientdetails.cloud_endpoint

        print(access_key,secret_key,s3_bucket,r2_bucket,r2_endpoint)

        video.status = "Processing"
        video.progress = 2
        db.session.commit()

        # Define the parent directory for processed videos
        parent_dir = "/var/www/html/video-processing/processed_videos"
        os.makedirs(parent_dir, exist_ok=True) 

        unique_folder = os.path.splitext(video.filename)[0]
        print("Processing video:", unique_folder)
        output_dir = os.path.join(parent_dir, unique_folder) 

        # get the file name of tempfile 
        print("started on:", time.strftime("%H:%M:%S", time.localtime()))
        try:
            # Run shell script to process the video
            result = subprocess.run(
                ["bash", "./process_video.sh", input_file],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
            )
            print("FFmpeg Output:", result.stdout)
            print("FFmpeg Errors:", result.stderr)
        
            print("completed on:", time.strftime("%H:%M:%S", time.localtime()))
            # Delete the video from local storage
            if os.path.exists(input_file):
                os.remove(input_file)
                print(f"Deleted local video file: {input_file}")


            # Update database with the processed video's status and URL
            if storage_option == "Server":
                video.video_url = f"/processed_videos/{unique_folder}/playlist.m3u8"
            elif storage_option.lower() == "s3":
                video.video_url = upload_to_cloud(video.id,output_dir, unique_folder, access_key, secret_key, r2_bucket, r2_endpoint)
            elif storage_option == "CloudflareR2":
                video.video_url = upload_to_cloud(video.id,output_dir, unique_folder, access_key, secret_key, r2_bucket, r2_endpoint)

            if thumbnail_path:
                video.thumbnail_url = upload_thumbnail_to_r2(thumbnail_path, thumb_folder, access_key, secret_key, r2_bucket, r2_endpoint)

            video.status = "Processed"
            db.session.commit()

        except subprocess.CalledProcessError as e:
            print(f"Error processing video: {e}")
            video.status = "Failed"
            db.session.commit()


def upload_to_s3(output_dir, folder_name, access_key, secret_key, bucket_name):
    """
    Upload processed video to S3.

    This function takes the following parameters:
    output_dir: The directory containing the processed video files.
    folder_name: The name of the folder to upload the video to.
    access_key: The AWS access key to use for authentication.
    secret_key: The AWS secret key to use for authentication.
    bucket_name: The name of the S3 bucket to upload the video to.

    It returns the URL of the uploaded video.
    """
    # Create a boto3 session using the provided AWS credentials
    session = boto3.session.Session(
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
    )

    # Get an S3 resource object using the session
    s3 = session.resource("s3")

    # Construct the path to the playlist file in the output directory
    playlist_path = os.path.join(output_dir, "playlist.m3u8")

    # Upload the playlist file to the specified S3 bucket and folder
    s3.Bucket(bucket_name).upload_file(playlist_path, f"{folder_name}/playlist.m3u8")

    # Return the URL of the uploaded video
    return f"https://{bucket_name}.s3.amazonaws.com/{folder_name}/playlist.m3u8"



def upload_file_to_cloud(local_file_path, s3_key, bucket_name, access_key, secret_key, endpoint):
    """
    Helper function to upload a single file to R2.
    """
    session = boto3.session.Session(
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
    )
    s3 = session.resource("s3", endpoint_url=endpoint)
    
    try:
        s3.Bucket(bucket_name).upload_file(local_file_path, s3_key)
        print(f"Uploaded: {local_file_path} -> {s3_key}")
        return True
    except Exception as e:
        print(f"Failed to upload {local_file_path}: {e}")
        return False

def upload_to_cloud(video_id, output_dir, folder_name, access_key, secret_key, bucket_name, endpoint):
    """
    Function to upload all files in a directory to Cloudflare R2 with real-time progress updates.
    """
    session = boto3.session.Session(
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
    )
    s3 = session.resource("s3", endpoint_url=endpoint)

    # Get the Video object from the database
    video = Video.query.get(video_id)

    # Collect all files for upload
    upload_tasks = []
    for root, _, files in os.walk(output_dir):
        for file_name in files:
            # Compute file paths and keys
            local_file_path = os.path.join(root, file_name)
            relative_path = os.path.relpath(local_file_path, output_dir)
            s3_key = f"{folder_name}/{relative_path}"
            
            # Add task to the list
            upload_tasks.append((local_file_path, s3_key))
    
    total_files = len(upload_tasks)
    print(f"Total files to upload: {total_files}")

    # Real-time progress updates with ThreadPoolExecutor
    uploaded_files = 0
    with ThreadPoolExecutor(max_workers=8) as executor:  # Adjust number of threads
        # Submit tasks and monitor progress
        future_to_task = {
            executor.submit(upload_file_to_cloud, task[0], task[1], bucket_name, access_key, secret_key, endpoint): task
            for task in upload_tasks
        }

        for future in as_completed(future_to_task):
            task = future_to_task[future]
            try:
                if future.result():  # Check if the upload was successful
                    uploaded_files += 1
                    # Update progress in the database
                    video.progress = int((uploaded_files / total_files) * 100)
                    db.session.commit()
                    print(f"Progress: {video.progress}%")
            except Exception as e:
                print(f"Task failed: {task}, Error: {e}")

    # Cleanup output directory
    try:
        import shutil
        shutil.rmtree(output_dir)
        print(f"Deleted folder: {output_dir}")
    except Exception as e:
        print(f"Failed to delete folder {output_dir}: {e}")

    # Return the URL of the uploaded video
    return f"{folder_name}/playlist.m3u8"



def upload_thumbnail_to_r2(thumbnail_path, folder_name, access_key, secret_key, r2_bucket, r2_endpoint):
    """
    Upload a thumbnail (a small image file) to Cloudflare R2 (a cloud-based object store).

    The thumbnail is stored in a file on the local file system, and we want to
    upload it to Cloudflare R2. The thumbnail will be stored in a folder on R2,
    with the same name as the folder name passed in as an argument.

    We use the Boto3 library to interact with the R2 API. Boto3 is the Amazon
    Web Services (AWS) SDK for Python, which allows Python developers to write
    software that makes use of Amazon services like Amazon S3 and Amazon EC2.
    Boto3 provides an easy-to-use, Pythonic API for AWS services.

    AWS credentials are required to use Boto3. We pass in the AWS access key
    and secret key as arguments, which are used to authenticate with the R2
    API.

    After uploading the thumbnail, we delete the local file to save space on
    the server.
    """
    session = boto3.session.Session(
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
    )
    
    # Create an S3 resource pointing to Cloudflare R2 endpoint
    # The S3 resource is an object that represents the S3 service.
    # We use the endpoint_url parameter to tell Boto3 where to find the
    # R2 API.
    s3 = session.resource("s3", endpoint_url=r2_endpoint)
    
    # Define the path (key) in the bucket where the thumbnail will be stored
    # The key is the path to the object in the bucket, and is used to
    # identify the object.
    # We use the os.path.basename function to get the name of the file
    # without the directory path.
    thumbnail_key = f"{os.path.basename(thumbnail_path)}"
    
    try:
        # Upload the thumbnail to the Cloudflare R2 bucket
        # The upload_file method takes two arguments: the local file path,
        # and the key (path) in the bucket where the file should be stored.
        s3.Bucket(r2_bucket).upload_file(thumbnail_path, thumbnail_key)
        print(f"Thumbnail uploaded successfully to {thumbnail_key}")
        
        # Delete the local thumbnail after upload
        # We use the os.path.isfile function to check if the file exists
        # before trying to delete it.
        if os.path.isfile(thumbnail_path):
            os.remove(thumbnail_path)
            print(f"Deleted local thumbnail: {thumbnail_path}")
        
        return thumbnail_key  # Returning the key (path) where the thumbnail is stored in R2
    except Exception as e:
        print(f"Error uploading thumbnail to Cloudflare R2: {e}")
        return None
