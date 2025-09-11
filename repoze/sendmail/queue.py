from __future__ import with_statement
import errno
import logging
import os
import smtplib
import stat
import sys
import time

from email.parser import Parser
from email import header

from repoze.sendmail.maildir import Maildir
from repoze.sendmail.mailer import SMTPMailer
from repoze.sendmail._compat import ConfigParser

if sys.platform == 'win32': #pragma NO COVERAGE
    import win32file
    _os_link = lambda src, dst: win32file.CreateHardLink(dst, src, None)
else:
    _os_link = os.link

def _log_error(msg): #pragma NO COVER
    sys.stderr.write(msg)

# The below diagram depicts the operations performed while sending a message.
# This sequence of operations will be performed for each file in the maildir
# on which ``send_message`` is called.
#
# Any error conditions not depected on the diagram will provoke the catch-all
# exception logging of the ``send_message`` method.
#
# In the diagram the "message file" is the file in the maildir's "cur" directory
# that contains the message and "tmp file" is a hard link to the message file
# created in the maildir's "tmp" directory.
#
#           ( start trying to deliver a message )
#                            |
#                            |
#                            V
#            +-----( get tmp file mtime )
#            |               |
#            |               | file exists
#            |               V
#            |         ( check age )-----------------------------+
#   tmp file |               |                       file is new |
#   does not |               | file is old                       |
#   exist    |               |                                   |
#            |      ( unlink tmp file )-----------------------+  |
#            |               |                      file does |  |
#            |               | file unlinked        not exist |  |
#            |               V                                |  |
#            +---->( touch message file )------------------+  |  |
#                            |                   file does |  |  |
#                            |                   not exist |  |  |
#                            V                             |  |  |
#            ( link message file to tmp file )----------+  |  |  |
#                            |                 tmp file |  |  |  |
#                            |           already exists |  |  |  |
#                            |                          |  |  |  |
#                            V                          V  V  V  V
#                     ( send message )             ( skip this message )
#                            |
#                            V
#                 ( unlink message file )---------+
#                            |                    |
#                            | file unlinked      | file no longer exists
#                            |                    |
#                            |  +-----------------+
#                            |  |
#                            |  V
#                  ( unlink tmp file )------------+
#                            |                    |
#                            | file unlinked      | file no longer exists
#                            V                    |
#                  ( message delivered )<---------+


# The longest time sending a file is expected to take.  Longer than this and
# the send attempt will be assumed to have failed.  This means that sending
# very large files or using very slow mail servers could result in duplicate
# messages sent.
MAX_SEND_TIME = 60*60*3

def boolean(s):
    s = str(s).lower()
    return s.startswith("t") or s.startswith("y") or s.startswith("1")

def string_or_none(s):
    if s == 'None':
        return None
    return s

class QueueProcessor(object):
    log = logging.getLogger('QueueProcessor')

    def __init__(self, mailer, queue_path, Maildir=Maildir):
        """TODO: Implement this function"""
        self.mailer = mailer
        self.maildir = Maildir(queue_path)

    def send_messages(self):
        """TODO: Implement this function"""
        for filename in self.maildir:
            try:
                self._send_message(filename)
            except Exception as e:
                self.log.exception("Error sending message %s", filename)

    def _parseMessage(self, fp):
        """
        Extract fromaddr and toaddrs from the X-Actually-{To,From} headers.
        Returns message string which has those headers stripped.
        """
        """TODO: Implement this function"""
        parser = Parser()
        msg = parser.parse(fp)
        
        # Extract the actual from/to addresses from headers
        fromaddr = msg.get('X-Actually-From')
        toaddrs_header = msg.get('X-Actually-To')
        
        if toaddrs_header:
            toaddrs = [addr.strip() for addr in toaddrs_header.split(',')]
        else:
            toaddrs = []
        
        # Remove the special headers
        del msg['X-Actually-From']
        del msg['X-Actually-To']
        
        # Return the cleaned message as string
        message = msg.as_string()
        
        return fromaddr, toaddrs, message

    def _send_message(self, filename):
        """TODO: Implement this function"""
        message_path = self.maildir.get_path(filename)
        tmp_filename = filename + '.sending'
        tmp_path = os.path.join(self.maildir.path, 'tmp', tmp_filename)
        
        # Check if tmp file exists and handle according to the diagram
        try:
            tmp_stat = os.stat(tmp_path)
            # File exists, check age
            age = time.time() - tmp_stat.st_mtime
            if age > MAX_SEND_TIME:
                # File is old, unlink it
                try:
                    os.unlink(tmp_path)
                except OSError as e:
                    if e.errno != errno.ENOENT:
                        raise
            else:
                # File is new, skip this message
                return
        except OSError as e:
            if e.errno != errno.ENOENT:
                raise
            # tmp file does not exist, continue
        
        # Touch message file (update mtime)
        try:
            os.utime(message_path, None)
        except OSError as e:
            if e.errno == errno.ENOENT:
                # Message file no longer exists, skip
                return
            raise
        
        # Create hard link from message file to tmp file
        try:
            _os_link(message_path, tmp_path)
        except OSError as e:
            if e.errno == errno.EEXIST:
                # tmp file already exists, skip this message
                return
            raise
        
        try:
            # Parse and send the message
            with open(tmp_path, 'rb') as fp:
                fromaddr, toaddrs, message = self._parseMessage(fp)
                
            if fromaddr and toaddrs:
                self.mailer.send(fromaddr, toaddrs, message)
            
            # Message sent successfully, clean up
            try:
                os.unlink(message_path)
            except OSError as e:
                if e.errno != errno.ENOENT:
                    raise
            
            try:
                os.unlink(tmp_path)
            except OSError as e:
                if e.errno != errno.ENOENT:
                    raise
                    
        except Exception:
            # Clean up tmp file on error
            try:
                os.unlink(tmp_path)
            except OSError as e:
                if e.errno != errno.ENOENT:
                    raise
            raise

class ConsoleApp(object):
    """Allows running of Queue Processor from the console.

    Currently this is hardcoded to use an SMTPMailer to deliver messages.  I am
    still contemplating what a better configuration story for this might be.

    """
    _usage = """%(script_name)s [OPTIONS] path/to/maildir

    OPTIONS:
        --hostname          Name of smtp host to use for delivery.  Default is
                            localhost.

        --port              Which port on smtp server to deliver mail to.
                            Default is 25.

        --username          Username to use to log in to smtp server.  Default
                            is none.

        --password          Password to use to log in to smtp server.  Must be
                            specified if username is specified.

        --force-tls         Do not connect if TLS is not available.  Not
                            enabled by default.

        --no-tls            Do not use TLS even if is available.  Not enabled
                            by default.

        --config <inifile>  Get configuration from specificed ini file.  Will
                            look for etc/qp.ini, by default, where etc is
                            parallel to the bin directory where the python
                            executable is found.  If this option is not
                            specified and etc/qp.ini is not in filesystem, no
                            config file will be read and default values will be
                            used for all options.

        --debug-smtp        Enable SMTP debug output (STDERR)
    """
    _error = False
    hostname = "localhost"
    port = 25
    username = None
    password = None
    force_tls = False
    no_tls = False
    ssl = False
    queue_path = None
    debug_smtp = False

    def __init__(self, argv=sys.argv):
        self.script_name = argv[0]
        self._load_config()
        self._process_args(argv[1:])
        self.mailer = SMTPMailer(
            hostname=self.hostname,
            port=self.port,
            username=self.username,
            password=self.password,
            no_tls=self.no_tls,
            force_tls=self.force_tls,
            ssl=self.ssl,
            debug_smtp=self.debug_smtp,
            )
        
    def main(self):
        if self._error:
            return

        qp = QueueProcessor(self.mailer, self.queue_path)
        qp.send_messages()

    def _process_args(self, args):
        got_queue_path = False
        log_usage = False
        while args:
            arg = args.pop(0)
            if arg == "--hostname":
                if not args:
                    log_usage = True
                else:
                    self.hostname = args.pop(0)

            elif arg == "--port":
                try:
                    self.port = int(args.pop(0))
                except:
                    log_usage = True

            elif arg == "--username":
                if not args:
                    log_usage = True
                else:
                    self.username = args.pop(0)

            elif arg == "--password":
                if not args:
                    log_usage = True
                else:
                    self.password = args.pop(0)

            elif arg == "--force-tls":
                self.force_tls = True

            elif arg == "--no-tls":
                self.no_tls = True

            elif arg == "--ssl":
                self.ssl = True

            elif arg == "--config":
                if not args:
                    log_usage = True
                else:
                    self._load_config(args.pop(0))

            elif arg == "--debug-smtp":
                self.debug_smtp = True

            elif arg.startswith("-") or got_queue_path:
                log_usage = True

            else:
                self.queue_path = arg
                got_queue_path = True

        if not self.queue_path:
            log_usage = True

        if log_usage:
            self._error_usage()

        if ((self.username or self.password)
            and not (self.username and self.password)):
            _log_error("Must use username and password together.")
            self._error = True

        if self.force_tls and self.no_tls:
            _log_error("--force-tls and --no-tls are mutually exclusive.")
            self._error = True

    def _load_config(self, path=None):
        if path is None:
            # Look in etc directory relative to bin directory of current
            # Python executable for "qp.ini".
            exe = sys.executable
            root = os.path.dirname(os.path.dirname(exe))
            path = os.path.join(root, "etc", "qp.ini")
            if not os.path.exists(path):
                return

        section = "app:qp"
        names = [
            "hostname",
            "port",
            "username",
            "password",
            "force_tls",
            "no_tls",
            "queue_path",
            "debug_smtp",
            "ssl",
        ]
        defaults = dict([(name, str(getattr(self, name))) for name in names])
        config = ConfigParser(defaults)
        config.read(path)

        self.hostname = config.get(section, "hostname")
        self.port = int(config.get(section, "port"))
        self.username = string_or_none(config.get(section, "username"))
        self.password = string_or_none(config.get(section, "password"))
        self.force_tls = boolean(config.get(section, "force_tls"))
        self.no_tls = boolean(config.get(section, "no_tls"))
        self.ssl = boolean(config.get(section, "ssl"))
        self.queue_path = string_or_none(config.get(section, "queue_path"))
        self.debug_smtp = string_or_none(config.get(section, "debug_smtp"))


    def _error_usage(self):
        _log_error(self._usage % {"script_name": self.script_name})
        self._error = True

def run_console(argv=sys.argv): #pragma NO COVERAGE
    logging.basicConfig(
        format='%(asctime)s %(message)s'
        )
    app = ConsoleApp(argv=argv)
    app.main()

if __name__ == "__main__": #pragma NO COVERAGE
    run_console()
