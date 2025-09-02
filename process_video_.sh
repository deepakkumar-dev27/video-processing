#!/bin/bash

# Function to display usage information
usage() {
    echo "Usage: $0 /path/to/input.mp4 [ /path/to/output_directory ]"
    exit 1
}

# Check if at least one argument (input file) is provided
if [ $# -lt 1 ]; then
    usage
fi

# Assign input file and output directory from arguments
INPUT_FILE="$1"

# Check if input file exists
if [ ! -f "$INPUT_FILE" ]; then
    echo "Error: Input file '$INPUT_FILE' does not exist."
    exit 1  
fi

# Check for required commands
for cmd in ffmpeg ffprobe; do
    if ! command -v $cmd &> /dev/null; then
        echo "Error: $cmd is not installed or not in PATH."
        exit 1
    fi
done

# Get the base filename without extension
FILENAME=$(basename "$INPUT_FILE")
BASENAME="${FILENAME%.*}"

# Set parent directory to store processed videos
PARENT_DIR="/var/www/html/backups/video-processing/processed_videos"

# Assign output directory
OUTPUT_DIR="$PARENT_DIR/$BASENAME"

# Remove existing output directory if it exists
if [ -d "$OUTPUT_DIR" ]; then
    echo "Output directory '$OUTPUT_DIR' already exists. Removing it to avoid unused .ts files."
    rm -rf "$OUTPUT_DIR"
fi
mkdir -p "$OUTPUT_DIR"

# Get video resolution
VIDEO_STREAM=$(ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=p=0 "$INPUT_FILE")
WIDTH=$(echo "$VIDEO_STREAM" | cut -d',' -f1)
HEIGHT=$(echo "$VIDEO_STREAM" | cut -d',' -f2)

# Get rotation metadata from side data (if available)
ROTATION=$(ffprobe -v error -select_streams v:0 -show_entries side_data_list -of json "$INPUT_FILE" | \
    grep -o '"rotation": [-0-9]*' | \
    sed 's/"rotation": //g' | \
    head -n 1 || echo "0")

if [ -z "$ROTATION" ]; then
    ROTATION=0
fi

# Normalize rotation values to standard values for easier comparison
if [ "$ROTATION" -eq "-90" ] || [ "$ROTATION" -eq "270" ]; then
    ORIENTATION="portrait"
    RESOLUTIONS=("1080x1920" "720x1280" "480x854")
elif [ "$ROTATION" -eq "90" ] || [ "$ROTATION" -eq "-270" ]; then
    ORIENTATION="portrait"
    RESOLUTIONS=("1080x1920" "720x1280" "480x854")
elif [ "$WIDTH" -lt "$HEIGHT" ]; then
    ORIENTATION="portrait"
    RESOLUTIONS=("1080x1920" "720x1280" "480x854")
else
    ORIENTATION="landscape"
    RESOLUTIONS=("1920x1080" "1280x720" "854x480")
fi

# Define CRF, bitrates, and output names
CRF_VALUES=("23" "25" "28")
BITRATES=("2M" "1.5M" "1M")
OUTPUTS=("high" "medium" "low")
PLAYLISTS=()

echo "processing started"

# Loop over the variants
for i in "${!RESOLUTIONS[@]}"; do
    RES="${RESOLUTIONS[$i]}"
    CRF="${CRF_VALUES[$i]}"
    BITRATE="${BITRATES[$i]}"
    OUTPUT_NAME="${OUTPUTS[$i]}"
    PLAYLIST="${OUTPUT_NAME}.m3u8"
    PLAYLISTS+=("$PLAYLIST")

    echo "Processing $OUTPUT_NAME ($RES)..."

    if ! ffmpeg -y -i "$INPUT_FILE" \
    -c:v libx264 -preset veryfast -crf "$CRF" -b:v "$BITRATE" -maxrate "$BITRATE" -bufsize "$BITRATE" \
    -vf "scale=$RES,rotate=$ROTATION" -c:a aac -ar 44100 -b:a 128k \
    -hls_time 10 -hls_list_size 0 -hls_flags independent_segments \
    -hls_segment_filename "$OUTPUT_DIR/${OUTPUT_NAME}_%03d.ts" \
    "$OUTPUT_DIR/$PLAYLIST"; then
        echo "Error: Failed to process $OUTPUT_NAME."
        exit 1
    fi

done

# Generate master playlist
MASTER_PLAYLIST="$OUTPUT_DIR/playlist.m3u8"

{
    echo "#EXTM3U"
    echo "#EXT-X-VERSION:3"

    for i in "${!RESOLUTIONS[@]}"; do
        RESOLUTION="${RESOLUTIONS[$i]}"
        OUTPUT_NAME="${OUTPUTS[$i]}"
        PLAYLIST="${OUTPUTS[$i]}.m3u8"
        BANDWIDTH=$(awk "BEGIN { printf \"%d\", ${BITRATES[$i]%M} * 1000000 + 128000 }")

        echo ""
        echo "#EXT-X-STREAM-INF:BANDWIDTH=$BANDWIDTH,RESOLUTION=$RESOLUTION"
        echo "$PLAYLIST"
    done
} > "$MASTER_PLAYLIST"

echo "Processing completed successfully."
echo "Output directory: $OUTPUT_DIR"
