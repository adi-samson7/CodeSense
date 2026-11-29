package com.example;

import java.util.List;

/** Something that can greet people. */
interface Greeting {
    String greet(String name);
}

/** Default greeter used by the inventory service. */
public class Greeter implements Greeting {
    private final String prefix;

    public Greeter(String prefix) {
        this.prefix = prefix;
    }

    @Override
    public String greet(String name) {
        return format(prefix, name);
    }

    private String format(String a, String b) {
        return a + ", " + b;
    }

    public int greetAll(List<String> names) {
        names.forEach(n -> greet(n));
        return names.size();
    }
}
