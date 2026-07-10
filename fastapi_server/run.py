import uvicorn

import sys

project_root = r"D:\Work\DeepVision\nexora-trading-framework"
if project_root not in sys.path:
    sys.path.append(project_root)


if __name__ == "__main__":
    uvicorn.run("fastapi_server.main:app", host="0.0.0.0", port=8000, reload=True)
