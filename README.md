# Debt tracker

Simple two-person debt/spending tracker (Flask + SQLite), dark mode, iOS home-screen ready.

## Publish the image
1. Push this repo to GitHub as `debtracker` (branch `main`).
2. GitHub Actions builds and pushes `ghcr.io/<your-username>/debtracker:latest` (amd64 + arm64).
3. In GitHub: your profile > Packages > debtracker > Package settings > Change visibility > Public
   (or `docker login ghcr.io` on your server instead).

## Run
Use `docker-compose.yml` (replace YOUR_GITHUB_USERNAME). Data lives in `/srv/docker/debtracker`.
Open http://SERVER-IP:8000, then Safari > Share > Add to Home Screen.
