"""The program's import name: `from translator import engine` finds engine.py in this folder, whatever the folder is called."""
import os

__path__ = [os.path.dirname(os.path.abspath(__file__))]
