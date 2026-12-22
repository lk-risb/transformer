"""The program's import name: `from translator import engine` finds engine.py in this folder, whatever the folder is called.
It also finds the two helper folders, so nobody has to set PYTHONPATH. They come last: a deployment's own modules win."""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
__path__ = [_HERE]
sys.path += [os.path.join(_HERE, name) for name in ("control", "generated") if os.path.join(_HERE, name) not in sys.path]
