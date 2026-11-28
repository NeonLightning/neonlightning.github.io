@echo off
setlocal

set "SOURCE_FOLDER=art"
set "DESTINATION_FOLDER=display"
set "IMAGEMAGICK_DIR=C:\Program Files\ImageMagick-7.1.2-Q16-HDRI"
set "PATH=%IMAGEMAGICK_DIR%;%PATH%"
set "IM_CONVERT=magick"

if not exist "%DESTINATION_FOLDER%" (
    mkdir "%DESTINATION_FOLDER%"
    echo Destination folder "%DESTINATION_FOLDER%" created.
) else (
    echo Destination folder "%DESTINATION_FOLDER%" already exists.
)

cd "%SOURCE_FOLDER%"
echo Changed directory to source folder: %cd%

for %%G in (*) do (
    echo Resizing file: %%G
    "%IM_CONVERT%" "%%G" -resize 100x100^> "../%DESTINATION_FOLDER%/%%~nG%%~xG"
    echo Resized and copied to "%DESTINATION_FOLDER%/%%~nG%%~xG"
)

cd ..
echo Returned to the original folder: %cd%
echo Image resizing complete.
pause