# YT Downloader

[**Λήψη για Windows 10 και 11 (64-bit)**](https://github.com/NikTheGeek1/yt-downloader/releases/latest/download/YT-Downloader-Setup.exe)

## Εγκατάσταση και χρήση

1. Εκτελέστε το **YT-Downloader-Setup.exe** μία φορά. Το πρόγραμμα εγκαθίσταται στον λογαριασμό σας και δημιουργεί συντόμευση στην επιφάνεια εργασίας. Περιλαμβάνει όλα τα απαραίτητα εργαλεία.
2. Αν έχετε ήδη φάκελο **τραγούδια**, πατήστε **Αλλαγή** και επιλέξτε τον. Διαφορετικά τα αρχεία αποθηκεύονται στη **Μουσική → τραγούδια**.
3. Αντιγράψτε τον σύνδεσμο ενός βίντεο από το YouTube. Επιστρέψτε στην εφαρμογή ή πατήστε **Επικόλληση**. Επιλέξτε κατηγορία για να ξεκινήσει η λήψη.
4. Αν υπάρχει παρόμοιος τίτλος, μπορείτε να ακυρώσετε ή να κρατήσετε και τα δύο αρχεία. Η εφαρμογή αποθηκεύει ένα MP3 στα 192 kbps ανά λήψη, ακόμη κι αν ο σύνδεσμος περιέχει λίστα αναπαραγωγής.
5. Με διπλό κλικ ακούτε το τραγούδι. Με δεξί κλικ μπορείτε να το διαγράψετε οριστικά μετά από επιβεβαίωση.

Χρησιμοποιήστε την εφαρμογή μόνο για περιεχόμενο που έχετε δικαίωμα να κατεβάσετε. Ορισμένα βίντεο απαιτούν σύνδεση στο YouTube ή δεν είναι διαθέσιμα.

## Ενημερώσεις

Η εφαρμογή ελέγχει για ενημερώσεις όταν ανοίγει και κάθε ώρα. Κατεβάζει την επόμενη έκδοση στο παρασκήνιο και την ενεργοποιεί αυτόματα την επόμενη φορά που θα ανοίξετε την ίδια συντόμευση. Μπορείτε επίσης να επιλέξετε **Επανεκκίνηση τώρα** όταν ολοκληρωθεί η λήψη. Χωρίς σύνδεση, η βιβλιοθήκη παραμένει διαθέσιμη. Τα τραγούδια παραμένουν στον φάκελό τους ακόμη και μετά την απεγκατάσταση.

Το αρχικό πρόγραμμα εγκατάστασης δεν έχει υπογραφή εκδότη Windows. Ενδέχεται να εμφανιστεί προειδοποίηση SmartScreen. Κατεβάστε το αρχείο από την [επίσημη έκδοση](https://github.com/NikTheGeek1/yt-downloader/releases/latest) και ελέγξτε το SHA-256 στο αρχείο SHA256SUMS.txt. Οι αυτόματες ενημερώσεις ελέγχονται με ξεχωριστή ψηφιακή υπογραφή.

## Διαγνωστικά

Οι εγκατεστημένες εκδόσεις στέλνουν τεχνικές αναφορές σφαλμάτων και προειδοποιήσεων στο Firebase. Περιλαμβάνονται η ώρα, τυχαίοι κωδικοί εγκατάστασης και συνεδρίας, εκδόσεις λογισμικού, το στάδιο της εργασίας, κωδικοί σφαλμάτων και θέσεις στον κώδικα. Οι αναφορές δεν περιλαμβάνουν συνδέσμους, τίτλους, ονόματα χρηστών, διαδρομές αρχείων, περιεχόμενο του προχείρου ή το πλήρες μήνυμα σφάλματος.

Από τα **Διαγνωστικά** μπορείτε να δείτε τον κωδικό υποστήριξης ή να επιλέξετε **Όχι** για διακοπή αποστολής και διαγραφή των εκκρεμών αναφορών. Αν θέλετε βοήθεια, δώστε τον κωδικό και την ώρα του προβλήματος στον υπεύθυνο υποστήριξης.

---

## Development

Use Python 3.13 with Tk. From this checkout run the following commands on macOS.

```sh
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
ruff check downloader tests packaging firebase run.py
python run.py
```

Source mode disables remote diagnostics and updates. The tests synthesize audio and serve it on loopback. They exercise yt-dlp, FFmpeg through PyAV, duplicate prevention, tamper rejection, runtime replacement and startup recovery.

See [release and support instructions](RELEASING.md). The app uses [yt-dlp](https://github.com/yt-dlp/yt-dlp), its [JavaScript components and Deno](https://github.com/yt-dlp/yt-dlp/wiki/EJS), and [PyAV](https://github.com/PyAV-Org/PyAV) with [FFmpeg](https://ffmpeg.org/). See [third-party notices](packaging/ThirdParty.txt) and [media sources and build scripts](https://github.com/NikTheGeek1/yt-downloader/releases/latest/download/media-sources.zip).
