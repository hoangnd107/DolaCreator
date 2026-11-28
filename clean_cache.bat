@echo off
title Chrome & Automation Cache Cleaner
echo ======================================================
echo          🧹 Chrome & Automation Cache Cleaner
echo ======================================================
echo.
echo Cleaning temporary files and orphan cache folders...
echo.

python -c "
import os, glob, shutil

temp_dir = os.environ.get('TEMP', '')
cleaned_count = 0
cleaned_bytes = 0

patterns = ['scoped_dir*', 'undetected_chromedriver*', 'chrome_BITS_*', 'chrome_url_fetcher_*']
for pat in patterns:
    for p in glob.glob(os.path.join(temp_dir, pat)):
        try:
            if os.path.isdir(p):
                for root, dirs, files in os.walk(p):
                    for f in files:
                        try:
                            fp = os.path.join(root, f)
                            cleaned_bytes += os.path.getsize(fp)
                        except Exception:
                            pass
                shutil.rmtree(p, ignore_errors=True)
                cleaned_count += 1
            elif os.path.isfile(p):
                cleaned_bytes += os.path.getsize(p)
                os.remove(p)
                cleaned_count += 1
        except Exception:
            pass

mb = cleaned_bytes / (1024 * 1024)
print(f'Successfully cleaned {cleaned_count} temporary folders ({mb:.1f} MB disk space freed)!')
"

echo.
echo ======================================================
echo Cleanup complete!
echo ======================================================
pause
