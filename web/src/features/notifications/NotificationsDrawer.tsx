import { useQueryClient } from '@tanstack/react-query'
import { Bell, CircleX, Info, TriangleAlert, type LucideIcon } from 'lucide-react'
import { toast } from 'sonner'

import {
  getListNotificationsQueryKey,
  useListNotifications,
  useMarkNotificationRead,
} from '@/api/generated/endpoints/notifications/notifications'
import { Button } from '@/components/ui/button'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from '@/components/ui/sheet'
import { formatDateTime, formatInteger } from '@/lib/format'
import { cn } from '@/lib/utils'

const LEVELS: Record<string, { icon: LucideIcon; word: string; tone: string }> = {
  info: { icon: Info, word: 'Info', tone: 'text-muted-foreground' },
  warning: { icon: TriangleAlert, word: 'Warning', tone: 'text-amber-600 dark:text-amber-400' },
  error: { icon: CircleX, word: 'Error', tone: 'text-destructive' },
}

/** Top-bar button with the unread count, opening the newest notifications of the paper sessions. */
export function NotificationsDrawer() {
  const queryClient = useQueryClient()
  // The scheduler writes notifications without the browser asking, so poll.
  const list = useListNotifications(undefined, { query: { refetchInterval: 30_000 } })
  const data = list.data?.status === 200 ? list.data.data : undefined
  const unread = data?.unread ?? 0
  const failed = () => toast.error('The notification could not be marked as read.')
  const markRead = useMarkNotificationRead({
    mutation: {
      onSuccess: (response) => {
        if (response.status !== 200) failed()
        return queryClient.invalidateQueries({ queryKey: getListNotificationsQueryKey() })
      },
      onError: failed,
    },
  })

  return (
    <Sheet>
      <SheetTrigger asChild>
        <Button variant="ghost" size="sm" aria-label={unread > 0 ? `Notifications, ${unread} unread` : 'Notifications'} className="gap-1">
          <Bell />
          {unread > 0 && (
            <span aria-hidden className="num rounded-full bg-primary px-1.5 text-[10px] leading-4 text-primary-foreground">
              {formatInteger(unread)}
            </span>
          )}
        </Button>
      </SheetTrigger>
      <SheetContent className="w-full gap-0 sm:max-w-lg">
        <SheetHeader>
          <SheetTitle>Notifications</SheetTitle>
          <SheetDescription>What the paper sessions reported, newest first.</SheetDescription>
        </SheetHeader>
        <ScrollArea className="min-h-0 flex-1">
          <div className="space-y-3 px-4 pb-4">
            {!data ? (
              <p className="text-muted-foreground">
                {list.isError || list.data ? 'Notifications are unavailable. Is the API running?' : 'Loading notifications.'}
              </p>
            ) : data.items.length === 0 ? (
              <p className="text-muted-foreground">No notifications yet.</p>
            ) : (
              <ul aria-label="Notification list" className="divide-y rounded-md border">
                {data.items.map((item) => {
                  const { icon: Icon, word, tone } = LEVELS[item.level] ?? LEVELS['info']!
                  return (
                    <li key={item.id} className={cn('space-y-1 px-3 py-2', item.read_at && 'opacity-60')}>
                      <p className="flex items-start gap-2 font-medium">
                        <Icon className={cn('mt-0.5 size-4 shrink-0', tone)} aria-hidden />
                        <span>
                          <span className="sr-only">{word}: </span>
                          {item.title}
                        </span>
                      </p>
                      <p className="text-muted-foreground">{item.body}</p>
                      <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
                        <time className="num">{formatDateTime(item.created_at)}</time>
                        {item.read_at ? (
                          <span>Read</span>
                        ) : (
                          <Button
                            variant="outline"
                            size="sm"
                            disabled={markRead.isPending}
                            aria-label={`Mark as read: ${item.title}`}
                            onClick={() => markRead.mutate({ notificationId: item.id })}
                          >
                            Mark as read
                          </Button>
                        )}
                      </div>
                    </li>
                  )
                })}
              </ul>
            )}
            {data && unread > data.items.filter((item) => !item.read_at).length && (
              <p className="text-xs text-muted-foreground">Only the newest {formatInteger(data.items.length)} are listed.</p>
            )}
          </div>
        </ScrollArea>
      </SheetContent>
    </Sheet>
  )
}
