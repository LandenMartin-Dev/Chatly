import os
import sys



def readFile(filepath: str) -> str:
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"[DEBUG] File not found: {filepath}")
        
    with open(filepath, "r", encoding="utf-8") as file:
        return file.read()



def writeFile(filepath: str, content: str) -> None:
    with open(filepath, encoding="utf-8") as file:
        file.write(content)