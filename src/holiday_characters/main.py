from fastapi import FastAPI

app = FastAPI(title="Holiday Characters")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
