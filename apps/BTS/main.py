# ./main.py
'''Entry point for the application. Initializes the Application class and starts the main event loop.'''

# Import libraries
import os
import sys

# Import modules
from app.application import Application

def resolve_root_dir():
    '''Resolve the application root directory: the executable's folder when frozen, otherwise this file's folder.'''

    # A frozen build resolves its resources next to the executable, so the operator can
    # edit config/, keep results/ and log.txt, and swap the build without touching the bundle.
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)

    return os.path.dirname(os.path.abspath(__file__))

def main():
    '''Main function to initialize and run the application.'''

    # Determine the root directory of the application
    root_dir = resolve_root_dir()

    # Initialize the Application class with the root directory
    app = Application(root_dir)

    # Start the main event loop of the application
    app.run()

if __name__ == "__main__":
    main()