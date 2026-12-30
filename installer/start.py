"""Where the installed Kuluchi begins."""

import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()  # understanding Urdu runs in a process of its own
    from kuluchi.__main__ import main

    main()
