import modal

image = (
    modal.Image.debian_slim()
    .pip_install(
        "pip>=25.1",            # keep pip modern
        "numpy==2.1.3",         # wheel exists for 3.13
        "pandas==2.2.3",        # 2.2.3 has 3.13 wheels; avoids building from source
        "streamlit==1.38.0",
        "supabase==2.6.0",
    )
)

app = modal.App("nascar-standings")

@app.function(
    image=image,
    secrets=[modal.Secret.from_name("SUPABASE_ENV")],
)
@modal.web_server(8000)
def serve():
    import os, subprocess
    cmd = [
        "streamlit", "run", "app/streamlit_app.py",
        "--server.port", "8000",
        "--server.address", "0.0.0.0",
    ]
    env = os.environ.copy()
    subprocess.run(cmd, env=env, check=True)
