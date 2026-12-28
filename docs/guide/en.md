# ALumenans user guide

This guide explains how to install the app, walks through the work on one interview, and says what the app protects and what it leaves to you.

<!-- Uncomment when the Russian guide exists: [Руководство на русском](ru.md) -->

## Install

<!-- Uncomment when version 1.0.0 is published: the two addresses work only from that release on.
<p align="center">
  <a href="https://github.com/hannah-arendt/alumenans/releases/latest/download/ALumenans-Setup.exe"><img src="../img/download-windows.svg" height="64" alt="Download for Windows"></a>
  &nbsp;&nbsp;
  <a href="https://github.com/hannah-arendt/alumenans/releases/latest/download/ALumenans-mac.zip"><img src="../img/download-mac.svg" height="64" alt="Download for Mac"></a>
</p>
-->

You need one of these computers, with a few gigabytes of free disk space:

- **Windows 10 or 11**, 64-bit.
- **A Mac with Apple Silicon** (M1 or newer) and macOS 14 (Sonoma) or newer.

The app is free. It has no accounts and no subscription.

### Windows

1. Download `ALumenans-Setup.exe` and open it.
2. Windows may say that it protected your PC from an unknown app. The warning means only that Windows does not know the publisher. Click **More info**, and then **Run anyway**.
3. Follow the installer.

<!-- CHECK: step 2 is written from what Windows usually shows for an unsigned installer, not from a test of our installer. -->

### Mac

1. Download `ALumenans-mac.zip` and double-click it to unpack it. Drag ALumenans into the Applications folder.
2. Open ALumenans. The first time, the Mac refuses and says that Apple could not check the app for malicious software. Click **Done**.
3. Open **System Settings → Privacy & Security** and scroll down to the Security section. It has a line about ALumenans with the button **Open Anyway**. Click it.
4. Confirm with your password or fingerprint, and click **Open**.

The Mac asks this only once.

<!-- TODO: we plan to sign the app by v1, so steps 3 and 4 will go away -->

### The first study needs the internet

The models that recognize speech and find personal data are not part of the download. The app fetches them when you open your first study: between one and two gigabytes for one language, once. This is the only time that the app uses the internet. After that it works offline, and your recordings and transcripts never leave the computer.

## The work on one interview

The app has a tab for each step. The strip of hints in each tab shows the keys that work at that moment, so this guide names only a few of them.

### 1. Create a study

A **study** is a folder that holds your interviews. It has one password, and all its recordings are in one language.

Click **Open a study folder…** and choose a folder. It may already contain your recordings. In a new folder the app asks for the language of the recordings and for a password, and creates the study. A folder that already holds a study opens with its password.

**Nobody can recover a forgotten password, and a password cannot be changed.** Choose a long one, and keep it where only you can find it.

<!-- SCREENSHOT study.png: the Study tab with three or four interviews at different stages (one not transcribed, one in work, one exported). -->
![The Study tab: the list of the study's interviews, each with its recording and the step where it was left](img/en/study.png)

### 2. Transcribe a recording

The Study tab lists the recordings in the folder (MP3, WAV, WMA, MP4, M4A or OGG files) as not transcribed. A recording that lies elsewhere is added with **+ Add a recording from another folder…**.

Open a recording, say how many speakers can be heard in it, and click **Transcribe**. If the interview was interrupted and lies in several files, add the other files as parts first, so that they are transcribed as one conversation.

<!-- TODO (Nadia): how long transcription takes, for example for one hour of recording on an ordinary laptop. -->

### 3. Proofread

The speech model makes mistakes. In most cases, you'll need to listen to the whole recording again as you read the transcript and correct the model's mistakes. To make spotting mistakes easier, the app underlines the words that the model was unsure about and the words that are not in its dictionary, and offers suggestions for what to replace them with.

- **Click a word** to hear the recording from there. Select several words to hear them on repeat.
- **Right-click an underlined word** to see what else the model heard. You can take the suggestion, keep the word as it is, or ask the study to remember the word, so that it is not underlined in any interview again.
- **Type in the text** to correct it, as in any editor. Every change is saved at once, and can be undone.
- **Give the speakers their names**, written as they occur in the conversation. The app can then find these names in the text and mask them.

Look at names with special care. A misheard ordinary word only makes the transcript worse, but a misheard name can slip past anonymization.

<!-- SCREENSHOT proofreading.png: the Proofreading tab with a few underlined words and the menu of one of them open (a suggestion, "Keep as it is", "Remember the word"). -->
![The Proofreading tab: a transcript with underlined words, and the menu of one of them with a suggested correction](img/en/proofreading.png)

### 4. Anonymize

The app highlights what looks like personal data: the names of people, organizations and places, phone numbers and e-mail addresses, ages and dates of birth. Beside the text is the **anonymization key**: the list of everything that was found. One person or place is one line of the key, however often the text names it.

You decide about each line:

- **Mask** it. Its words are replaced with a pseudonym, such as "Person 1", or with one that you type. The app tries its best to put the pseudonym into the grammatical form of the words it replaces.
- **Leave it visible**, when it is a name, but it gives nobody away: for example, a country or a public figure. It is still useful to have all the mentions of the same name in the text marked as such, even if you decide not to mask them: you can later change your decision with one click, without having to collect the mentions again.
- **Not personal data**, when the app was wrong (these words are not names at all).

Nothing is masked until you decide. If the app missed something, select the words in the text and mask them yourself. If it put two people with the same name on one line, move the occurrence out of that line. If it split one person over two lines, merge them.

**The app does not find everything, and it cannot judge what gives a person away.** A profession, a rare event or a detail of a life story can identify the respondent without any name. Read the whole text once more before you share it.

<!-- SCREENSHOT anonymization.png: the Anonymization tab with most of the key decided, some lines masked and some left visible, and one line selected. -->
![The Anonymization tab: the transcript with pseudonyms in place of names, and the key with the decision about each line](img/en/anonymization.png)

### 5. Export

When everything that the app found is decided, the Export tab saves the anonymized interview as a plain text file. This file is not encrypted, because it is meant for other people.

The file is saved under a **name for export**, and not under the name that you worked with, which is often the respondent's. The app proposes a neutral name and warns you if the name that you type contains something that the interview masks.

<!-- TODO: saving the key, when it is built: what the file is, how it is protected, and that it must be kept apart from the anonymized text. -->

When the work is done, **Forget the original…** deletes the interview from the study folder and, if you ask, its recording. This cannot be undone.

<!-- SCREENSHOT export.png: the Export tab of an interview in which everything is decided, after the text was saved. -->
![The Export tab: the name for export, the button that saves the anonymized text, and "Forget the original"](img/en/export.png)

## What ALumenans protects, and what it leaves to you

**The app protects the transcript.** From the moment a recording is transcribed, its text and all your work on it are on the disk only in encrypted files, which open with the study's password. Someone who gets hold of the study folder, for example on a lost laptop or in a backup, cannot read them without the password.

The rest is yours to take care of:

- **The recordings are not encrypted.** The app reads a recording where you keep it and does not change it. We recommend deleting the recordings when the work is done.
- **File names are not encrypted.** An interview's file is named after its recording. If the name of a recording says who the respondent is, give the recording a neutral name before you transcribe it.
- **The password is the only lock.** Anyone who knows it can read the study, and a short password can be guessed by someone who has the files.
- **An open study can be read by anyone at your computer.** Close the app when you leave the computer.
- **Deleting is ordinary deleting.** "Forget the original" removes the files as your system would. It does not overwrite them, so a specialist with access to the disk might restore them.
- **Study files are working files.** They are not meant to be sent to other people. What you share is the anonymized text.

To copy a study to another disk or computer, close the app first and copy the whole folder.

## Updating and removing the app

The app never goes online on its own, so it does not look for updates. To update, download the new version and install it in the same way. Your studies stay as they are.

To remove the app:

- **Windows:** uninstall ALumenans in the system's list of installed apps. This also deletes the downloaded models.
- **Mac:** delete ALumenans from Applications, and delete the folder `~/Library/Application Support/ALumenans`, which holds the downloaded models.

Removing the app never touches a study folder.

## Getting help

Write to [alumenans-devs@arendtlabs.org](mailto:alumenans-devs@arendtlabs.org), in English or in Russian. Please do not attach recordings, transcripts or files of a study: describe what happened in words, and add a picture of the window only if it shows nothing confidential.
