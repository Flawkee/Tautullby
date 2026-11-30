---
title: Custom Notification Conditions
sidebar_position: 8
---

Open a notification agent, select **Conditions**, and add a rule for the event you want to allow. A notification is sent when the condition logic evaluates to true.

## Filter by user or library

| Goal | Property | Operator | Value |
| --- | --- | --- | --- |
| Allow playback notifications for one viewer | Username | is | `alice` |
| Exclude a viewer from playback notifications | Username | is not | `alice` |
| Exclude a library from Recently Added notifications | Library Name | is not | `4K Movies` |

Use the exact account and library names shown in Tautullby.

## Combine conditions

The default uses `AND` between rules. Use **Condition Logic** when you need a different combination, such as `{1} and ({2} or {3})`.

To exclude multiple values for one property, put the values in a single **is not** condition. Two separate exclusions joined by `OR` allow each value through because the other exclusion is true.

## Apply conditions to different triggers

Conditions apply to every trigger on the agent. Duplicate the agent when playback and Recently Added notifications need different rules. Use properties available for the trigger. For example, **Username** is available for playback events. A Recently Added event has library and item details.
