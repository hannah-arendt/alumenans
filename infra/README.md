# Infrastructure for the developers

This folder describes, as Terraform, what the team keeps in the Google Cloud project `al-alumenans`:

- **A Windows test machine** (`windows_vm.tf`, `startup.ps1`). Developers connect to it by remote desktop to test the app on Windows by hand. It is stopped when nobody uses it.
- **A public bucket of builds** (`builds.tf`). The `publish` job of CI copies the Windows installer and the macOS app there after every run in which all build jobs succeeded. A published build is deleted after 30 days.
- **The two buckets of the test corpus** (`corpus.tf`). `tests/corpus/README.md` says what they hold and how to copy to and from them. Terraform refuses to delete them.

Every command below is a target of the root `Makefile`, which also holds the project, the zone and the names.

## What you need

- `gcloud`, signed in (`gcloud auth login`) with an account that is a member of the group `alumenans-devs` and has the writer role on the project.
- A remote desktop client: Windows App on a Mac, Remmina or FreeRDP on Linux.
- Terraform 1.5 or newer, only if you change the infrastructure or replace the machine.

## Using the Windows machine

1. Once, and again after the machine was replaced: `make winvm-password`. It creates a Windows account named after your Google account and prints its password. Keep the password, because it is shown only this once.
2. `make winvm-connect` starts the machine and opens a tunnel. Leave it running in its terminal.
3. Open `infra/windows-vm.rdp` in the remote desktop client and sign in with the account from step 1. The file points the client at `localhost:3389`, the local end of the tunnel, and turns on sound and the shared clipboard.
4. When you are done, press Ctrl-C in the terminal of step 2 and run `make winvm-stop`.

The machine costs about $0.30 an hour while it runs, and about $8 a month for its disk when it is stopped. A schedule stops it every day at 20:00 Pacific time, in case somebody forgot. Windows allows two remote sessions concurrently.

The machine runs Windows Server 2025, because Google Cloud offers no Windows 10 or 11. A fault that appears only on those needs a real Windows computer. The machine is in the cloud, so use only the public test recordings on it.

## Installing a build on the machine

In PowerShell on the machine:

```powershell
Install-ALumenans                       # the newest build of main
Install-ALumenans my-branch             # the newest build of a branch
Install-ALumenans -Commit <full hash>   # the build of one commit
Install-ALumenans my-branch -Interactive
```

The command downloads the installer, runs it silently and starts the app. With `-Interactive` it shows the installer's own pages and starts nothing. The installer installs for your Windows account only, so one developer's build does not replace another's.

The first `Install-ALumenans` in a Windows account also adds the Russian keyboard layout to that account. Win+Space switches between the layouts.

A branch has a build once CI has run for it. For a branch that has no pull request yet, start CI by hand: `gh workflow run ci.yml --ref my-branch`.

Windows does not show its warning about a file from the internet for a build that was downloaded this way. To see what a tester sees, download the installer in Edge from the address below.

## Test recordings on the machine

In PowerShell on the machine, `Get-ALumenansCorpus` downloads the public test recordings into the folder "ALumenans corpus" in your Documents. The recordings lie directly in that folder, each named after its case, so you can create a study in it.

## Builds for testers

A published build has a stable address that needs no sign-in:

```
https://storage.googleapis.com/al-alumenans-builds/branches/<branch>/ALumenans-Setup.exe
https://storage.googleapis.com/al-alumenans-builds/branches/<branch>/ALumenans-mac.zip
https://storage.googleapis.com/al-alumenans-builds/commits/<full hash>/ALumenans-Setup.exe
https://storage.googleapis.com/al-alumenans-builds/commits/<full hash>/ALumenans-mac.zip
```

The summary page of a CI run lists the four links of that run. A pull request from a fork is not published.

## A clean machine

`make winvm-fresh` replaces the machine with a new one, which takes a few minutes. Everything on the old machine is lost, the Windows accounts included, so every developer runs `make winvm-password` again.

## Changing the infrastructure

Applying needs the owner role on the project, because the configuration grants roles. It also needs credentials for Terraform: `gcloud auth application-default login`.

- `make tf-validate` checks the files and needs no credentials.
- `make tf-plan` shows what would change.
- `make tf-apply` shows the changes, asks, and makes them.

The state is in the bucket `al-alumenans-tfstate`. The provider lock file `.terraform.lock.hcl` is committed; after raising the provider's version constraint, run `terraform -chdir=infra init -upgrade`.

A change to `startup.ps1` takes effect when the machine next boots. The script runs at every boot, and its output is in the serial log: `gcloud compute instances get-serial-port-output alumenans-windows --project=al-alumenans --zone=us-west1-b`.

### Setting it up in a new project

1. `make tf-services` enables the APIs.
2. `make tf-state-bucket` creates the bucket for the state.
3. `make tf-apply` creates everything else.
4. `terraform -chdir=infra output workload_identity_provider` prints the name that the `publish` job in `.github/workflows/ci.yml` must pass to `google-github-actions/auth`. The name contains the project's number.
