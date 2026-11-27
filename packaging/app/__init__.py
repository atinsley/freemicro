"""Briefcase's startup package for FreeMicro.app - see ``packaging/README.md``.

Briefcase runs ``python -m <app_name>``, and the app is named ``app`` so its
bundle identifier comes out as ``com.freemicro.app``. This shim only exists
inside the bundle; it hands straight over to :mod:`freemicro.app_main`.
"""
