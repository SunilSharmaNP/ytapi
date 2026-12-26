@echo off
REM ==============================================================================
REM SSYtDl Private Media API — Windows Heroku Deployment Script
REM ==============================================================================

echo ==========================================================
echo   Deploying SSYtDl Private API to Heroku Container Stack  
echo ==========================================================

where heroku >nul 2>nul
if %errorlevel% neq 0 (
    echo ERROR: Heroku CLI is not installed.
    echo Please install it from: https://devcenter.heroku.com/articles/heroku-cli
    pause
    exit /b 1
)

where docker >nul 2>nul
if %errorlevel% neq 0 (
    echo ERROR: Docker is not installed or not in PATH.
    echo Please install Docker Desktop and start it: https://www.docker.com/
    pause
    exit /b 1
)

set /p APP_NAME=Enter Heroku App Name (e.g. ssytdl-api-yourname): 
if "%APP_NAME%"=="" (
    set APP_NAME=ssytdl-api-%RANDOM%
)

set /p PRIVATE_API_KEY=Enter Private API Key (or enter any 32-character secret): 
if "%PRIVATE_API_KEY%"=="" (
    set PRIVATE_API_KEY=ssytdl-secret-%RANDOM%-%RANDOM%-%RANDOM%
)

set /p YOUTUBE_DATA_API_KEY=Enter YouTube Data API v3 Key (optional, press Enter to skip): 

echo.
echo Logging into Heroku Container Registry...
call heroku container:login

echo.
echo Creating Heroku App on Container Stack...
call heroku create %APP_NAME% --stack=container

echo.
echo Setting Heroku environment variables...
call heroku config:set -a %APP_NAME% APP_ENV=production PRIVATE_API_KEY=%PRIVATE_API_KEY% YOUTUBE_DATA_API_KEY=%YOUTUBE_DATA_API_KEY% MAX_UPLOAD_SIZE_MB=100 MAX_TOTAL_STORAGE_MB=350 MAX_CONCURRENT_JOBS=2 JOB_RETENTION_SECONDS=1800

echo.
echo Building and pushing Docker container to Heroku...
call heroku container:push web -a %APP_NAME%

echo.
echo Releasing container on Heroku...
call heroku container:release web -a %APP_NAME%

echo.
echo ==========================================================
echo   SUCCESS! Your API is Deployed on Heroku!
echo ==========================================================
echo API Base URL: https://%APP_NAME%.herokuapp.com
echo Private API Key: %PRIVATE_API_KEY%
echo.
echo Update your PHP website's api-config.php with these details.
echo.
pause
