@echo off
setlocal enabledelayedexpansion

:: ==========================================
:: Usage: push_folder.bat "Commit message" "https://github.com/user/repo.git" "ghp_token" "you@example.com" "username"
:: ==========================================
set "COMMIT_MSG=%~1"
set "REPO_URL=%~2"
set "GITHUB_PAT=%~3"
set "GIT_EMAIL=%~4"
set "GIT_USER=%~5"

:: Optional defaults (replace if you want them pre-filled)
if "%GIT_EMAIL%"=="" set "GIT_EMAIL=your-email@example.com"
if "%GIT_USER%"=="" set "GIT_USER=your-github-username"
if "%GITHUB_PAT%"=="" set "GITHUB_PAT=%GITHUB_TOKEN%"

:: Prompt for missing info
if "%COMMIT_MSG%"=="" set /p "COMMIT_MSG=Enter commit message: "
if "%COMMIT_MSG%"=="" (
    echo [ERROR] Commit message is required.
    pause
    exit /b 1
)

if "%REPO_URL%"=="" (
    for /f "delims=" %%r in ('git remote get-url origin 2^>nul') do set "REPO_URL=%%r"
)
if "%REPO_URL%"=="" set /p "REPO_URL=Enter GitHub Repo URL (https://github.com/user/repo.git): "
if "%REPO_URL%"=="" (
    echo [ERROR] Repository URL is required.
    pause
    exit /b 1
)

if "%GITHUB_PAT%"=="" set /p "GITHUB_PAT=Enter GitHub PAT: "
if "%GITHUB_PAT%"=="" (
    echo [ERROR] GitHub PAT is required.
    pause
    exit /b 1
)

:: Initialize repo if .git does not exist yet
if not exist ".git" (
    echo Initializing new Git repository in "%cd%"...
    git init -b main
    if errorlevel 1 goto :fail
)

:: Set local Git email and name
git config user.email "%GIT_EMAIL%"
if not "%GIT_USER%"=="" git config user.name "%GIT_USER%"

:: Ensure branch name is captured
for /f "delims=" %%b in ('git rev-parse --abbrev-ref HEAD 2^>nul') do set "BRANCH=%%b"
if "%BRANCH%"=="" set "BRANCH=main"
if "%BRANCH%"=="HEAD" set "BRANCH=main"

:: Clean URL and attach PAT for push
set "CLEAN_URL=%REPO_URL:https://=%"
set "CLEAN_URL=%CLEAN_URL:http://=%"
for /f "tokens=2 delims=@" %%u in ("!CLEAN_URL!") do (
    if not "%%u"=="" set "CLEAN_URL=%%u"
)
set "AUTH_URL=https://x-access-token:%GITHUB_PAT%@!CLEAN_URL!"

:: Stage ALL files in this folder and all subfolders
echo.
echo Adding all files from "%cd%"...
git add -A
if errorlevel 1 goto :fail

echo.
echo Staged files summary:
git status --short

echo.
echo Committing with email %GIT_EMAIL%...
git commit -m "%COMMIT_MSG%"
if errorlevel 1 (
    echo [INFO] Nothing new to commit or commit skipped.
)

echo.
echo Pushing all files to %REPO_URL% (branch: %BRANCH%)...
git push -u "%AUTH_URL%" HEAD:%BRANCH%
if errorlevel 1 goto :fail

:: Save clean remote origin without token
git remote remove origin >nul 2>&1
git remote add origin "https://!CLEAN_URL!" >nul 2>&1

echo.
echo [SUCCESS] Folder pushed to GitHub.
pause
exit /b 0

:fail
echo.
echo [ERROR] Push failed. Check your PAT permissions, repo URL, or if the remote repo already has commits.
pause
exit /b 1