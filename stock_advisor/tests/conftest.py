import os

os.environ.setdefault("OMP_NUM_THREADS", "1")  # parallel test runs would otherwise fight over cores
