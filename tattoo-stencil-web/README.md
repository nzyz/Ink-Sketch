# Tattoo Stencil Generator (Flask + Replicate)

A minimal prototype web app to generate tattoo-style stencils using Replicate models. Intended for beginners practicing on fake skin.

## Quick start

1. Create a Python virtual environment and install dependencies:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

2. Copy `.env.example` to `.env` and set your Replicate API token and a model identifier:

```bash
copy .env.example .env
# edit .env to add your REPLICATE_API_TOKEN and REPLICATE_MODEL
```

3. Run the app:

```bash
python app.py
```

4. Open http://localhost:5000 and try prompts such as "simple rose line art, bold lines, high contrast".

## Notes
- Pick a Replicate model that supports text-to-image or image-to-image. Set the model identifier in `REPLICATE_MODEL`.
- This prototype saves uploaded reference files in `uploads/`.
- The app converts generated images into black-and-white stencil line art before showing them.
- Use the slider to reprocess the current stencil with a different line thickness.

## UI & polish
- Modern responsive layout, onboarding tooltip, spinner while processing, and print-friendly styling.

## Windows quick bootstrap

```powershell
.\bootstrap.ps1
```

## Tests

```powershell
.\.venv\Scripts\Activate.ps1
pytest
```
