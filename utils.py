import boto3
from botocore.config import Config

def generate_signed_url(bucket_name, object_key, endpoint, access_key, secret_key):
    """
    Generate a SigV4 signed URL for secure access.
    """
    session = boto3.session.Session(
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
    )
    config = Config(signature_version="s3v4") 
    s3_client = session.client("s3", endpoint_url=endpoint, config=config)

    try:
        signed_url = s3_client.generate_presigned_url(
            ClientMethod="get_object",
            Params={"Bucket": bucket_name, "Key": object_key},
            ExpiresIn=3600,  # URL validity in seconds
        )
        return signed_url
    except Exception as e:
        print(f"Error generating signed URL: {e}")
        return None
