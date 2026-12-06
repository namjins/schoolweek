use strict;
use warnings;
use Fcntl qw(O_CREAT O_RDWR LOCK_EX LOCK_NB);
use File::Path qw(remove_tree);

my ($home) = @ARGV;
die "Could not find the home folder.\n" unless defined $home && $home =~ m{^/};
$home =~ s{/$}{};
my $config = "$home/.config";
exit unless -e $config;

my $lock_path = "$config/.schoolweek-local.lock";
sysopen(my $lock, $lock_path, O_CREAT | O_RDWR, 0600)
    or die "Could not open the Schoolweek data lock: $!\n";
flock($lock, LOCK_EX | LOCK_NB)
    or die "Schoolweek data is in use. Quit any other copy, including the terminal launcher, and retry uninstall.\n";

opendir(my $dir, $config) or die "Could not read $config: $!\n";
my @backups = grep { /\Aschoolweek-local-backup-[0-9a-f]{12}\z/ && -d "$config/$_" } readdir($dir);
closedir($dir);
my @targets = map { "$config/$_" } ('schoolweek-local', @backups);
remove_tree(@targets, { safe => 1, error => \my $errors });
if (@$errors) {
    my @messages = map { my ($path, $message) = %$_; "$path: $message" } @$errors;
    die "Some Schoolweek data could not be removed:\n" . join("\n", @messages) . "\n";
}
# Keep the empty lock file so another process cannot lock a replacement inode.
