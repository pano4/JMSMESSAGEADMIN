# JMS MESSAGE ADMIN

Maximo script to browse and delete JMS queue messages.

`ZZ_JMSMESSAGEADMIN` is a Jython automation script for IBM Maximo / Maximo Manage. It serves a small web page that lists the integration (MIF) JMS queues configured in Maximo. From there you can count, inspect and delete the messages in each queue, for example to clean up `cqinerr` or check what is stuck in a sequential queue.

## Features

- **Queue list:** shows every Maximo queue, with all properties, allow to count messages
![Queues](img/queue_list.png "Queues")



- **Queue page:** shows the total number of messages in the queue (counted straight away, without a selector), the queue's configuration and a query form:
![Queue](img/queue.png "Queue")


- **Message table:** one row per message, with the JMS headers and a column for every message property (`MEAMessageID`, `INTERFACE`, `SENDER`, …).
![Messages](img/messages.png "Messages")

- **Message properties and body:** 
![Message](img/message.png "Message")


- Messages are deleted by `JMSMessageID` or a choosed selector
- Every deletion is written to the Maximo log (in script logger), with the user name and the message IDs.

## How it works

The script talks to the queues with plain JMS calls: it looks up the queue and its connection factory through JNDI (`InitialContext`), and reads messages with a `QueueBrowser`. Messages are deleted with Maximo's own MIC service, `MicServiceRemote.deleteQueueData(queueName, "JMSMessageID = '<id>'", 1, null)`, one call per message. It does not use `psdi.iface.jms.JMSQueueBrowser`, and it does not write files to the global directory.

The JMS classes are called dynamically, so the script works with both `javax.jms` and `jakarta.jms`.

## Requirements

- IBM Maximo 7.6.1.x or Maximo Manage (MAS), with automation scripts that can be called over HTTP and that support the `responseHeaders` variable.
- The Maximo JMS integration queues are configured in **External Systems → Add/Modify Queues**.
- The script must run on a Maximo server/JVM that can reach those queues through JNDI.
- If your JMS provider requires a login, set the `mxe.int.queueusercred` system property to `user:password`.

## Installation

1. In Maximo, open **Automation Scripts** and choose **Create → Script**.
2. Create the script:
   - **Script:** `ZZ_JMSMESSAGEADMIN`
   - **Language:** `python`
   - **Source:** the contents of `src/ZZ_JMSMESSAGEADMIN.py`
3. Save it and set the script to **Active**.
4. Restrict who can run it using Maximo's security for automation scripts. The script does no permission checks of its own, and anyone who can run it can delete messages.

## Usage

While logged in to Maximo, open:

```
https://<host>/maximo/api/script/ZZ_JMSMESSAGEADMIN
```

On older 7.6 systems, use `https://<host>/maximo/oslc/script/ZZ_JMSMESSAGEADMIN` instead.

Queries and deletions are sent as form POSTs to the same script URL.

## Notes

- **Messages can vanish before you delete them.** On queues that Maximo is actively consuming, such as a `cqin` with its message-driven beans running, a message can be processed between the query and the delete. The page reports those messages as "not found".
- **Count only can be slow.** It reads through every matching message, which takes a while on very large queues.
- **Deletions can't be undone.** Export or copy anything you might need before deleting it.
