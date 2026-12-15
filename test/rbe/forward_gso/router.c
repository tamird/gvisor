#include <fcntl.h>
#include <net/if.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

int main(int argc, char **argv) {
  int fd = open("/proc/sys/net/ipv4/ip_forward", O_WRONLY);
  if (fd < 0 || write(fd, "1\n", 2) != 2 || close(fd) < 0) {
    perror("enable IPv4 forwarding");
    return 1;
  }
  fd = socket(AF_INET, SOCK_DGRAM, 0);
  if (fd < 0) {
    perror("socket");
    return 1;
  }
  printf("ready");
  for (int i = 1; i < argc; i++) {
    struct ifreq ifr = {0};
    snprintf(ifr.ifr_name, sizeof(ifr.ifr_name), "%s", argv[i]);
    if (ioctl(fd, SIOCGIFMTU, &ifr) < 0) {
      perror("SIOCGIFMTU");
      return 1;
    }
    int mtu = ifr.ifr_mtu;
    if (ioctl(fd, SIOCGIFFLAGS, &ifr) < 0) {
      perror("SIOCGIFFLAGS");
      return 1;
    }
    printf(" %s:%d:%d", argv[i], mtu, !!(ifr.ifr_flags & IFF_MULTICAST));
  }
  close(fd);
  putchar('\n');
  fflush(stdout);
  for (;;) pause();
}
